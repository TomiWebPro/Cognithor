"""Structured logger for harness & app past-action errors."""

from __future__ import annotations

import datetime
import json
import logging
import os
import threading
from pathlib import Path
from typing import Any, Optional

from secure_db_service import SecureDbService

logger = logging.getLogger(__name__)

_MAX_FIELD_CHARS = 2000


def classify_past_action_error(
    role: str,
    content: str,
    *,
    app_id: Optional[str] = None,
    summary: Optional[str] = None,
) -> Optional[dict[str, Optional[str]]]:
    """Return error metadata if a past-action row represents a harness/app error.

    Only ``assistant`` (HARNESS) rows are classified so user prompts or hints
    that happen to mention error text are never mislogged as failures.
    """
    if (role or "").lower() != "assistant":
        return None

    text = (content or "").strip()
    parsed: Optional[dict[str, Any]] = None
    if text.startswith("{"):
        try:
            obj = json.loads(text)
            if isinstance(obj, dict):
                parsed = obj
        except (ValueError, TypeError):
            parsed = None

    is_error = False
    error_message = ""

    if parsed is not None:
        if parsed.get("type") == "error" or parsed.get("success") is False:
            is_error = True
        raw_err = parsed.get("error")
        if isinstance(raw_err, str) and raw_err.strip():
            is_error = True
            error_message = raw_err.strip()

    if not is_error and summary:
        lowered_sum = summary.lower()
        if "failed" in lowered_sum or "exception" in lowered_sum or "error" in lowered_sum:
            is_error = True

    if not is_error:
        return None

    if not error_message:
        error_message = (summary or text or "Unknown error").strip()
    if len(error_message) > _MAX_FIELD_CHARS:
        error_message = error_message[: _MAX_FIELD_CHARS - 3] + "..."

    category = _categorize_error(error_message, summary)
    return {
        "category": category,
        "error_message": error_message,
        "app_id": app_id,
        "summary": summary,
    }


def _categorize_error(error_message: str, summary: Optional[str] = None) -> str:
    msg = error_message or ""
    low = msg.lower()
    if "Unknown command:" in msg:
        return "unknown_command"
    if "Path access denied" in msg:
        return "path_access_denied"
    if "not installed or not enabled" in msg or "is a tab id, not an app id" in msg:
        return "app_not_installed"
    if "No handler registered for app" in msg:
        return "no_handler"
    if "Invalid time format" in msg or "in the past" in low:
        return "invalid_time_format"
    if "Unknown op:" in msg or "Unknown message id" in msg:
        return "unknown_op_or_id"
    if "handler exception:" in low or (summary and "exception" in summary.lower()):
        return "handler_exception"
    if "not found" in low:
        return "not_found"
    if any(
        tok in msg
        for tok in (
            "required for",
            "must be an integer",
            "must be a number",
            "Each item must be a JSON object",
            "required",
        )
    ):
        return "missing_or_invalid_param"
    return "other_error"


class PastActionErrorLogger:
    """Persists past-action errors to SQLite (untrimmed) and an optional JSONL file."""

    def __init__(
        self,
        svc: SecureDbService,
        error_log_path: Optional[str | Path] = None,
    ):
        self._svc = svc
        self._lock = threading.Lock()
        self._log_path = self._resolve_log_path(svc, error_log_path)
        self._init_db()

    @staticmethod
    def _resolve_log_path(
        svc: SecureDbService,
        explicit: Optional[str | Path],
    ) -> Optional[Path]:
        if explicit is not None:
            p = Path(explicit)
            return None if str(p) == ":memory:" else p
        env_path = os.environ.get("COGNITHOR_PAST_ACTION_ERROR_LOG")
        if env_path:
            return Path(env_path)
        db_path = getattr(svc, "db_path", None)
        if db_path is not None and str(db_path) != ":memory:":
            return Path(db_path).parent / "past_action_errors.jsonl"
        return None

    def _init_db(self) -> None:
        self._svc.execute_script_once(
            "past_action_errors",
            """
            CREATE TABLE IF NOT EXISTS past_action_errors (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                past_action_id INTEGER,
                agent_id       TEXT NOT NULL,
                app_id         TEXT,
                category       TEXT NOT NULL,
                error_message  TEXT NOT NULL,
                raw_content    TEXT NOT NULL,
                summary        TEXT,
                created_at     TEXT DEFAULT (datetime('now')),
                bot_timestamp  TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_pa_errors_created
                ON past_action_errors(created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_pa_errors_agent_cat
                ON past_action_errors(agent_id, category);
            """,
        )

    def log_if_error(
        self,
        agent_id: str,
        role: str,
        content: str,
        *,
        app_id: Optional[str] = None,
        summary: Optional[str] = None,
        created_at: Optional[str] = None,
        bot_timestamp: Optional[str] = None,
        past_action_id: Optional[int] = None,
    ) -> Optional[dict[str, Any]]:
        """Inspect a recorded past action and log it if it is an error.

        Best-effort: exceptions are logged and swallowed so action recording
        never fails due to error-telemetry issues.
        """
        try:
            info = classify_past_action_error(
                role, content, app_id=app_id, summary=summary
            )
            if info is None:
                return None

            ts = created_at or datetime.datetime.now(datetime.timezone.utc).isoformat()
            raw_bounded = (content or "")[:_MAX_FIELD_CHARS]
            cur = self._svc.execute(
                """INSERT INTO past_action_errors (
                       past_action_id, agent_id, app_id, category,
                       error_message, raw_content, summary,
                       created_at, bot_timestamp
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    past_action_id,
                    agent_id,
                    app_id,
                    info["category"],
                    info["error_message"],
                    raw_bounded,
                    summary,
                    ts,
                    bot_timestamp,
                ),
            )
            entry = {
                "id": cur.lastrowid,
                "past_action_id": past_action_id,
                "agent_id": agent_id,
                "app_id": app_id,
                "category": info["category"],
                "error_message": info["error_message"],
                "raw_content": raw_bounded,
                "summary": summary,
                "created_at": ts,
                "bot_timestamp": bot_timestamp,
            }
            self._write_jsonl(entry)
            logger.warning(
                "PAST_ACTION_ERROR agent=%s app=%s category=%s msg=%s",
                agent_id,
                app_id or "-",
                info["category"],
                info["error_message"],
            )
            return entry
        except Exception:
            logger.exception("Failed to log past-action error for agent %s", agent_id)
            return None

    def _write_jsonl(self, entry: dict[str, Any]) -> None:
        if self._log_path is None:
            return
        with self._lock:
            self._log_path.parent.mkdir(parents=True, exist_ok=True)
            with self._log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def query_errors(
        self,
        *,
        agent_id: Optional[str] = None,
        category: Optional[str] = None,
        app_id: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if agent_id:
            clauses.append("agent_id = ?")
            params.append(agent_id)
        if category:
            clauses.append("category = ?")
            params.append(category)
        if app_id:
            clauses.append("app_id = ?")
            params.append(app_id)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        bounded_limit = max(1, min(int(limit), 500))
        bounded_offset = max(0, int(offset))
        rows = self._svc.query(
            f"""SELECT id, past_action_id, agent_id, app_id, category,
                       error_message, raw_content, summary, created_at, bot_timestamp
                FROM past_action_errors
                {where}
                ORDER BY id DESC
                LIMIT ? OFFSET ?""",
            (*params, bounded_limit, bounded_offset),
        )
        return [dict(r) for r in rows]

    def summarize_errors(self, *, agent_id: Optional[str] = None) -> dict[str, Any]:
        where = "WHERE agent_id = ?" if agent_id else ""
        params = (agent_id,) if agent_id else ()

        total_row = self._svc.query_one(
            f"SELECT COUNT(*) AS cnt FROM past_action_errors {where}",
            params,
        )
        total = total_row["cnt"] if total_row else 0

        by_cat = [
            dict(r)
            for r in self._svc.query(
                f"""SELECT category, COUNT(*) AS count
                    FROM past_action_errors {where}
                    GROUP BY category
                    ORDER BY count DESC""",
                params,
            )
        ]
        by_app = [
            dict(r)
            for r in self._svc.query(
                f"""SELECT COALESCE(app_id, '(none)') AS app_id, COUNT(*) AS count
                    FROM past_action_errors {where}
                    GROUP BY app_id
                    ORDER BY count DESC""",
                params,
            )
        ]
        by_agent = [
            dict(r)
            for r in self._svc.query(
                f"""SELECT agent_id, COUNT(*) AS count
                    FROM past_action_errors {where}
                    GROUP BY agent_id
                    ORDER BY count DESC""",
                params,
            )
        ]
        return {
            "total": total,
            "by_category": by_cat,
            "by_app": by_app,
            "by_agent": by_agent,
        }

    def backfill_from_past_actions(self) -> int:
        """Backfill existing error rows from ``past_actions`` not yet logged."""
        rows = self._svc.query(
            """SELECT pa.id, pa.agent_id, pa.role, pa.content, pa.app_id,
                      pa.summary, pa.created_at, pa.bot_timestamp
               FROM past_actions pa
               WHERE pa.role = 'assistant'
                 AND NOT EXISTS (
                     SELECT 1 FROM past_action_errors e
                     WHERE e.past_action_id = pa.id
                 )
               ORDER BY pa.id ASC"""
        )
        inserted = 0
        for r in rows:
            logged = self.log_if_error(
                r["agent_id"],
                r["role"],
                r["content"],
                app_id=r["app_id"],
                summary=r["summary"],
                created_at=r["created_at"],
                bot_timestamp=r["bot_timestamp"],
                past_action_id=r["id"],
            )
            if logged is not None:
                inserted += 1
        return inserted
