from __future__ import annotations

import datetime
import logging
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Optional

from core.past_action.error_logger import PastActionErrorLogger
from secure_db_service import SecureDbService

logger = logging.getLogger(__name__)

# Issue #199: presentation-only collapse of consecutive identical past-action
# lines in the rendered tab. Set to False to restore one line per stored action
# (e.g. for debugging exact repetition); storage and max_count are unaffected.
COLLAPSE_REPEATED_ACTIONS = True

# Hard per-line bound for the rendered __past_actions__ tab. History is what an
# agent reasons from, so this is deliberately generous rather than
# token-economical. E11b sweep (2026-12-17): a legitimate 4,760-char model reply
# was cut at 4000 to a 4,021-char row and its tail was unrecoverable the next
# turn (recall failed), while 64000 kept the whole reply (recall 2/2); a
# 500,000-char legacy row still renders bounded at 64011. The context budget +
# compaction govern the tab overall; this only stops one pathological row from
# re-paying megabytes every turn.
MAX_DISPLAY_CHARS = 64000


def max_display_chars() -> int:
    """Per-row display cap for the rendered past-actions tab.

    Research E11b: env-overridable per server process
    (``COGNITHOR_PA_DISPLAY_CHARS``) so the defaults sweep can compare the
    production value against raised ceilings without patching code. Unset env
    reproduces the production default exactly.
    """
    try:
        return max(500, int(os.environ.get("COGNITHOR_PA_DISPLAY_CHARS",
                                          MAX_DISPLAY_CHARS)))
    except ValueError:
        return MAX_DISPLAY_CHARS


def past_actions_help_lines(max_count: int, agent_can_change: bool = False) -> list[str]:
    """Static header lines shared by both past-actions renderers (issue #199).

    The old two-sentence explanation was ~230 chars and was duplicated in this
    module and in ``PastActionsHandler``. Keep a single compact status line;
    the dynamic action lines and the config command form stay unchanged.
    """
    lines = [f"  Window: last {max_count} actions"]
    if agent_can_change:
        lines.append('  To change: {"command": "config", "max_past_actions": <number>}')
    return lines


if TYPE_CHECKING:
    from core.time import TimeService


@dataclass
class PastActionRecord:
    id: Optional[int] = None
    agent_id: str = ""
    role: str = ""
    content: str = ""
    app_id: Optional[str] = None
    summary: Optional[str] = None
    created_at: Optional[str] = None
    bot_timestamp: Optional[str] = None


class PastActionsService:
    def __init__(self, svc: SecureDbService, *, error_log_path: Optional[str] = None):
        self._svc = svc
        self._init_db()
        self.error_logger = PastActionErrorLogger(svc, error_log_path=error_log_path)

    def _init_db(self) -> None:
        self._svc.execute_script_once('past_actions', """
            CREATE TABLE IF NOT EXISTS past_actions (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_id      TEXT NOT NULL,
                role          TEXT NOT NULL,
                content       TEXT NOT NULL,
                app_id        TEXT,
                summary       TEXT,
                created_at    TEXT DEFAULT (datetime('now')),
                bot_timestamp TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_past_actions_agent
                ON past_actions(agent_id, created_at);
        """)
        for col in ("bot_timestamp", "app_id", "summary"):
            try:
                self._svc.execute(
                    f"ALTER TABLE past_actions ADD COLUMN {col} TEXT"
                )
            except Exception:
                pass

    def record_action(
        self,
        agent_id: str,
        role: str,
        content: str,
        *,
        app_id: Optional[str] = None,
        summary: Optional[str] = None,
        time_svc: Optional[TimeService] = None,
    ) -> PastActionRecord:
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        bot_ts = time_svc.now().isoformat() if time_svc else None
        cur = self._svc.execute(
            """INSERT INTO past_actions (agent_id, role, content, app_id, summary, created_at, bot_timestamp)
             VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (agent_id, role, content, app_id, summary, now, bot_ts),
        )
        self.error_logger.log_if_error(
            agent_id,
            role,
            content,
            app_id=app_id,
            summary=summary,
            created_at=now,
            bot_timestamp=bot_ts,
            past_action_id=cur.lastrowid,
        )
        return PastActionRecord(
            id=cur.lastrowid,
            agent_id=agent_id,
            role=role,
            content=content,
            app_id=app_id,
            summary=summary,
            created_at=now,
            bot_timestamp=bot_ts,
        )

    def trim_actions(self, agent_id: str, max_count: int) -> int:
        total = self.count_actions(agent_id)
        if total <= max_count:
            return 0
        to_delete = total - max_count
        self._svc.execute(
            """DELETE FROM past_actions
             WHERE id IN (
                 SELECT id FROM past_actions
                 WHERE agent_id = ?
                 ORDER BY created_at ASC
                 LIMIT ?
             )""",
            (agent_id, to_delete),
        )
        return to_delete

    def get_recent_action_meta(
        self,
        agent_id: str,
        max_count: int = 15,
    ) -> list[dict]:
        """Lightweight renderer input for the per-turn tab rebuild (#453).

        The ``__past_actions__`` interface shows at most a ``MAX_DISPLAY_CHARS``
        tail of each action plus role/app/timestamp labels. Selecting the full
        ``content`` column only to slice a short tail re-transfers unbounded
        history every turn; the SQL slice plus the length check below reproduce
        the exact ``[:MAX-3] + "..."`` rendering. Content wins over summary:
        the summary of an app row is a one-line label ("2 matches in 6 files")
        and the model needs the actual result body to act on it. 4000 chars is
        a hard bound, not a token-economy choice - history is what the agent
        reasons from. ``get_recent_actions()`` stays lossless for API callers.
        """
        limit = max_display_chars()
        rows = self._svc.query(
            f"""SELECT id, role, app_id, bot_timestamp,
             substr(COALESCE(NULLIF(content, ''), summary, ''), 1, {limit + 1}) AS display
             FROM past_actions
             WHERE agent_id = ?
             ORDER BY created_at DESC, id DESC
             LIMIT ?""",
            (agent_id, max_count),
        )
        return [dict(r) for r in reversed(rows)]

    def get_recent_actions(
        self,
        agent_id: str,
        max_count: int = 15,
    ) -> list[PastActionRecord]:
        rows = self._svc.query(
            """SELECT * FROM past_actions
             WHERE agent_id = ?
             ORDER BY created_at DESC
             LIMIT ?""",
            (agent_id, max_count),
        )
        return [self._row_to_record(r) for r in reversed(rows)]

    def batch_get_recent_actions(
        self,
        agent_ids: list[str],
        max_count: int = 5,
    ) -> dict[str, list[PastActionRecord]]:
        if not agent_ids:
            return {}
        if max_count <= 0:
            return {aid: [] for aid in agent_ids}
        placeholders = ",".join("?" for _ in agent_ids)
        # Bound the scan to the newest max_count rows per agent (issue #033).
        # A window function ranks rows inside SQLite so only the rows actually
        # needed are materialized in Python, instead of reading every history
        # row for every agent and truncating afterwards. The id tiebreaker
        # keeps the (second-precision) created_at ordering deterministic.
        rows = self._svc.query(
            f"""SELECT * FROM (
                    SELECT pa.*, ROW_NUMBER() OVER (
                        PARTITION BY pa.agent_id
                        ORDER BY pa.created_at DESC, pa.id DESC
                    ) AS _rn
                    FROM past_actions pa
                    WHERE pa.agent_id IN ({placeholders})
                )
                WHERE _rn <= ?
                ORDER BY created_at DESC, id DESC""",
            (*agent_ids, max_count),
        )
        grouped: dict[str, list] = {aid: [] for aid in agent_ids}
        for r in rows:
            aid = r["agent_id"]
            if aid in grouped and len(grouped[aid]) < max_count:
                grouped[aid].append(self._row_to_record(r))
        for aid in grouped:
            grouped[aid].reverse()
        return grouped

    def count_actions(self, agent_id: str) -> int:
        row = self._svc.query_one(
            "SELECT COUNT(*) AS cnt FROM past_actions WHERE agent_id = ?",
            (agent_id,),
        )
        return row["cnt"] if row else 0

    def get_error_logs(
        self,
        *,
        agent_id: Optional[str] = None,
        category: Optional[str] = None,
        app_id: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        return self.error_logger.query_errors(
            agent_id=agent_id,
            category=category,
            app_id=app_id,
            limit=limit,
            offset=offset,
        )

    def get_error_summary(self, *, agent_id: Optional[str] = None) -> dict[str, Any]:
        return self.error_logger.summarize_errors(agent_id=agent_id)

    def clear_actions(self, agent_id: str) -> int:
        self._svc.execute(
            "DELETE FROM past_actions WHERE agent_id = ?",
            (agent_id,),
        )
        return self._svc.changes if hasattr(self._svc, 'changes') else 0

    def generate_tab_interface(
        self,
        agent_id: str,
        max_count: int = 15,
        agent_can_change: bool = False,
    ) -> Optional[str]:
        # Issue #453: render from the projected meta rows, not full bodies.
        actions = self.get_recent_action_meta(agent_id, max_count)
        if not actions:
            return None

        lines = ["[Past Actions]"]
        lines.append("")
        lines.extend(past_actions_help_lines(max_count, agent_can_change))
        lines.append("")
        # Issue #199: collapse runs of consecutive actions that render to the
        # same role/app label + display text into one line with a repeat count.
        # Presentation-only: timestamps are ignored for grouping (the most
        # recent one is kept), distinct events still render in chronological
        # order, and storage/max_count semantics are untouched. A collapsed
        # line is otherwise byte-identical to the old per-action rendering.
        rendered: list[tuple[str, str, int]] = []  # (label+display, ts, count)
        for a in actions:
            raw_role = (a["role"] or "").lower()
            if raw_role == "user":
                role_label = "YOU"
            elif raw_role == "assistant":
                role_label = "HARNESS"
            else:
                role_label = (a["role"] or "").upper() if raw_role in ("system", "agent") else a["role"]
            display = a["display"] or ""
            limit = max_display_chars()
            if len(display) > limit:
                display = display[:limit - 3] + "..."
            if a["app_id"]:
                # Issue #316: rows stored before the ingestion cap must not
                # re-inflate the role label on every rebuild.
                app_id = a["app_id"]
                if len(app_id) > 120:
                    app_id = app_id[:103] + "..."
                role_label = f"{role_label} [{app_id}]"
            ts = ""
            if a["bot_timestamp"]:
                try:
                    dt = datetime.datetime.fromisoformat(a["bot_timestamp"])
                    ts = dt.strftime("[%Y-%m-%d %H:%M:%S] ")
                except Exception:
                    pass
            body = f"{role_label}: {display}"
            if COLLAPSE_REPEATED_ACTIONS and rendered and rendered[-1][0] == body:
                prev_body, _prev_ts, count = rendered[-1]
                rendered[-1] = (prev_body, ts, count + 1)
            else:
                rendered.append((body, ts, 1))

        for body, ts, count in rendered:
            suffix = f"  (x{count})" if count > 1 else ""
            lines.append(f"  {ts}{body}{suffix}")

        return "\n".join(lines)

    def _row_to_record(self, row) -> PastActionRecord:
        try:
            bt = row["bot_timestamp"]
        except (IndexError, KeyError, TypeError):
            bt = None
        try:
            ai = row["app_id"]
        except (IndexError, KeyError, TypeError):
            ai = None
        try:
            sm = row["summary"]
        except (IndexError, KeyError, TypeError):
            sm = None
        return PastActionRecord(
            id=row["id"],
            agent_id=row["agent_id"],
            role=row["role"],
            content=row["content"],
            app_id=ai,
            summary=sm,
            created_at=row["created_at"],
            bot_timestamp=bt,
        )
