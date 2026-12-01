from __future__ import annotations

import datetime
import json
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional

from secure_db_service import SecureDbService

logger = logging.getLogger(__name__)

# Issue #203: `list_diary` is re-rendered into every rebuilt context, so both
# dispatch paths share these bounds instead of duplicating them (and drifting).
# The per-entry cap preserves the existing #073 behaviour; the count cap bounds
# the number of entries the command can inject in a single call.
LIST_DIARY_COMMAND_CAP = 20
LIST_DIARY_CONTENT_CAP = 2000

if TYPE_CHECKING:
    from core.time import TimeService


@dataclass
class DiaryEntry:
    id: Optional[int] = None
    agent_id: str = ""
    date: str = ""
    content: str = ""
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class DiaryService:
    def __init__(self, svc: SecureDbService):
        self._svc = svc
        self._init_db()

    def _init_db(self) -> None:
        self._svc.execute_script_once('agent_diary', """
            CREATE TABLE IF NOT EXISTS agent_diary (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_id   TEXT NOT NULL,
                date       TEXT NOT NULL,
                content    TEXT NOT NULL,
                created_at TEXT DEFAULT (datetime('now')),
                updated_at TEXT DEFAULT (datetime('now')),
                UNIQUE(agent_id, date)
            );
            CREATE INDEX IF NOT EXISTS idx_agent_diary_agent
                ON agent_diary(agent_id, date);
        """)

    def _today(self, time_svc: Optional[TimeService] = None) -> str:
        if time_svc:
            return time_svc.now().strftime("%Y-%m-%d")
        return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")

    def append_diary(
        self,
        agent_id: str,
        content: str,
        time_svc: Optional[TimeService] = None,
    ) -> dict:
        today = self._today(time_svc)
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()

        existing = self._svc.query_one(
            "SELECT content FROM agent_diary WHERE agent_id = ? AND date = ?",
            (agent_id, today),
        )

        if existing:
            new_content = existing["content"] + "\n" + content
            self._svc.execute(
                "UPDATE agent_diary SET content = ?, updated_at = ? WHERE agent_id = ? AND date = ?",
                (new_content, now, agent_id, today),
            )
        else:
            self._svc.execute(
                """INSERT INTO agent_diary (agent_id, date, content, created_at, updated_at)
                 VALUES (?, ?, ?, ?, ?)""",
                (agent_id, today, content, now, now),
            )

        return {
            "success": True,
            "date": today,
            "type": "diary",
            "past_action_summary": f"Appended to diary ({today})",
        }

    def get_entry_tail(self, agent_id: str, date: str,
                         max_chars: int = 1200) -> Optional[dict]:
        """Return the diary tail without transferring the full body (#326).

        The ``__diary__`` tab renders only the last ~1.2 KB (a suffix of the
        append-only body), plus total line/char counts. All three are
        computed in SQL so a megabyte day costs one short row, not a full
        re-read + re-split every turn. Storage and ``list_diary`` stay
        lossless via :meth:`get_entry`.
        """
        row = self._svc.query_one(
            "SELECT length(content) AS total_chars, "
            "length(content) - length(replace(content, char(10), '')) + 1 AS total_lines, "
            "substr(content, -?) AS tail "
            "FROM agent_diary WHERE agent_id = ? AND date = ?",
            (max_chars, agent_id, date),
        )
        if row is None:
            return None
        return {"total_chars": row["total_chars"] or 0,
                "total_lines": row["total_lines"] or 0,
                "tail": row["tail"] or ""}

    def get_entry(self, agent_id: str, date: str) -> Optional[DiaryEntry]:
        row = self._svc.query_one(
            "SELECT * FROM agent_diary WHERE agent_id = ? AND date = ?",
            (agent_id, date),
        )
        if row is None:
            return None
        return self._row_to_entry(row)

    def list_entries(
        self,
        agent_id: str,
        date: Optional[str] = None,
        limit: Optional[int] = None,
    ) -> list[DiaryEntry]:
        """List diary rows, newest first.

        Issue #203: callers that render into a rebuilt context may pass a
        ``limit`` so the ``LIMIT`` is applied in SQL (not by slicing a fully
        materialized result set in Python). The default is unchanged for the
        system-tab and API callers that need the full history.
        """
        where = "agent_id = ?"
        params: list = [agent_id]
        if date:
            where += " AND date = ?"
            params.append(date)
        sql = f"SELECT * FROM agent_diary WHERE {where} ORDER BY date DESC, id DESC"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(int(limit))
        rows = self._svc.query(sql, tuple(params))
        return [self._row_to_entry(r) for r in rows]

    def count_entries(self, agent_id: str, date: Optional[str] = None) -> int:
        """Total diary rows for the agent (optionally on one date)."""
        if date:
            row = self._svc.query_one(
                "SELECT COUNT(*) AS n FROM agent_diary WHERE agent_id = ? AND date = ?",
                (agent_id, date),
            )
        else:
            row = self._svc.query_one(
                "SELECT COUNT(*) AS n FROM agent_diary WHERE agent_id = ?",
                (agent_id,),
            )
        return int(row["n"]) if row else 0

    def list_diary_command_payload(
        self, agent_id: str, date: Optional[str] = None
    ) -> dict:
        """Single bounded payload for the ``list_diary`` command (#203).

        Both ``AgentRunner`` and the simulator call this helper, so the
        executed result, the recorded past action and the in-turn view cannot
        drift on the cap, the per-entry truncation or the provenance fields.
        ``total_count``/``truncated`` make omitted entries observable to the
        human/agent rather than silently dropping them.
        """
        total = self.count_entries(agent_id, date=date)
        entries = self.list_entries(agent_id, date=date, limit=LIST_DIARY_COMMAND_CAP)
        data = []
        for e in entries:
            content = e.content or ""
            if len(content) > LIST_DIARY_CONTENT_CAP:
                content = content[:LIST_DIARY_CONTENT_CAP] + "\n...[truncated]"
            data.append({
                "date": e.date,
                "content": content,
                "created_at": e.created_at,
                "updated_at": e.updated_at,
            })
        return {
            "entries": data,
            "total_count": total,
            "truncated": total > len(data),
        }

    def batch_list_entries(self, agent_ids: list[str]) -> dict[str, list[DiaryEntry]]:
        if not agent_ids:
            return {}
        placeholders = ",".join("?" for _ in agent_ids)
        rows = self._svc.query(
            f"SELECT * FROM agent_diary WHERE agent_id IN ({placeholders}) ORDER BY date DESC",
            agent_ids,
        )
        grouped: dict[str, list] = {aid: [] for aid in agent_ids}
        for r in rows:
            aid = r["agent_id"]
            if aid in grouped:
                grouped[aid].append(self._row_to_entry(r))
        return grouped

    def get_latest_preview(self, agent_id: str, chars: int = 200) -> Optional[str]:
        """Newest entry's head slice without transferring its body (#315)."""
        row = self._svc.query_one(
            "SELECT substr(content, 1, ?) AS head FROM agent_diary "
            "WHERE agent_id = ? ORDER BY date DESC, id DESC LIMIT 1",
            (chars, agent_id),
        )
        if row is None or row["head"] is None:
            return None
        return row["head"]

    def batch_counts(self, agent_ids: list[str]) -> dict[str, int]:
        """Per-agent diary row counts for the runtime endpoints (#315)."""
        if not agent_ids:
            return {}
        placeholders = ",".join("?" for _ in agent_ids)
        rows = self._svc.query(
            f"SELECT agent_id, COUNT(*) AS n FROM agent_diary "
            f"WHERE agent_id IN ({placeholders}) GROUP BY agent_id",
            agent_ids,
        )
        counts = {aid: 0 for aid in agent_ids}
        for r in rows:
            if r["agent_id"] in counts:
                counts[r["agent_id"]] = int(r["n"])
        return counts

    def batch_latest_previews(
        self, agent_ids: list[str], chars: int = 200
    ) -> dict[str, Optional[str]]:
        """Newest entry's head slice per agent, without bodies (#315)."""
        if not agent_ids:
            return {}
        placeholders = ",".join("?" for _ in agent_ids)
        rows = self._svc.query(
            f"""SELECT agent_id, substr(content, 1, ?) AS head FROM (
                    SELECT agent_id, content,
                        ROW_NUMBER() OVER (
                            PARTITION BY agent_id ORDER BY date DESC, id DESC
                        ) AS rn
                    FROM agent_diary WHERE agent_id IN ({placeholders})
                ) WHERE rn = 1""",
            [chars] + agent_ids,
        )
        previews: dict[str, Optional[str]] = {aid: None for aid in agent_ids}
        for r in rows:
            if r["agent_id"] in previews:
                previews[r["agent_id"]] = r["head"]
        return previews

    def _row_to_entry(self, row) -> DiaryEntry:
        return DiaryEntry(
            id=row["id"],
            agent_id=row["agent_id"],
            date=row["date"],
            content=row["content"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )
