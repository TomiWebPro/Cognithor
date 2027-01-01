from __future__ import annotations

import datetime
import json
import logging
import os
from typing import Optional

from secure_db_service import SecureDbService
from core.app.app_manager import AppHandler

logger = logging.getLogger(__name__)

# Issue #199: a note body has no length bound, and every open `__note__` tab is
# Notes are the agent's own memory tier and are re-rendered into the prompt on
# every context rebuild. The preview stays bounded only as a hard safety net
# (the context renderer also enforces the overall budget); history is what the
# agent reasons from, so this is deliberately generous rather than economical.
# Full text stays in storage (NotesManager is untouched) and remains available
# via list_notes / agent_notes. Mirrors the diary-tier cap in
# core/diary/diary_handler.py (#048). E11b sweep (2026-12-17): a legitimate
# 12.1k-char note rendered truncated at 40 lines / 8000 chars (47 lines shown,
# tail line absent) and renders in full at 400/64000 (127 lines); a
# 500,000-char stored note still renders bounded (64,404 chars).
_NOTE_TAB_MAX_LINES = 400
_NOTE_TAB_MAX_CHARS = 64000


def _note_tab_max_lines() -> int:
    """Note-tab preview line cap (E11b sweep: env-overridable per process)."""
    try:
        return max(1, int(os.environ.get("COGNITHOR_NOTE_TAB_MAX_LINES",
                                         _NOTE_TAB_MAX_LINES)))
    except ValueError:
        return _NOTE_TAB_MAX_LINES


def _note_tab_max_chars() -> int:
    """Note-tab preview char cap (E11b sweep: env-overridable per process)."""
    try:
        return max(200, int(os.environ.get("COGNITHOR_NOTE_TAB_MAX_CHARS",
                                           _NOTE_TAB_MAX_CHARS)))
    except ValueError:
        return _NOTE_TAB_MAX_CHARS

# Issue #457: bounds for the list_notes command payload (mirrors the diary's
# LIST_DIARY_COMMAND_CAP/LIST_DIARY_CONTENT_CAP so the full-content recovery
# path the __note__ tab advertises stays bounded on both dispatch paths).
LIST_NOTES_COMMAND_CAP = 20
LIST_NOTES_CONTENT_CAP = 8000

# Issues #251/#258: the model-controlled title is rendered verbatim in the
# __note__ header on every rebuild (the tab-label cap #242 does not cover it),
# and max_interactions has no ceiling (immortal notes). Bound both here so
# storage written before the dispatch-path caps cannot bypass them.
_NOTE_TITLE_MAX_CHARS = 120
_NOTE_TITLE_SUFFIX = "... [truncated]"
_NOTE_LIFETIME_CAP = 100000


def _truncate_note_title(title) -> str:
    text = str(title or "")
    if len(text) <= _NOTE_TITLE_MAX_CHARS:
        return text
    return text[:_NOTE_TITLE_MAX_CHARS - len(_NOTE_TITLE_SUFFIX)] + _NOTE_TITLE_SUFFIX


class NotesManager:
    def __init__(self, svc: SecureDbService):
        self._svc = svc
        self._init_db()

    def _init_db(self) -> None:
        self._svc.execute_script_once('agent_notes', """
            CREATE TABLE IF NOT EXISTS agent_notes (
                id                TEXT PRIMARY KEY,
                agent_id          TEXT NOT NULL,
                title             TEXT DEFAULT '',
                content           TEXT DEFAULT '',
                max_interactions  INTEGER DEFAULT 10,
                interaction_count INTEGER DEFAULT 0,
                created_at        TEXT DEFAULT (datetime('now')),
                updated_at        TEXT DEFAULT (datetime('now'))
            );
            CREATE INDEX IF NOT EXISTS idx_agent_notes_agent
                ON agent_notes(agent_id);
        """)

    def _generate_note_id(self) -> str:
        import secrets
        import string
        chars = string.ascii_lowercase + string.digits
        for _ in range(100):
            # Issue #144: crypto-random ids (were random.choices — guessable).
            nid = ''.join(secrets.choice(chars) for _ in range(8))
            existing = self._svc.query_one(
                "SELECT id FROM agent_notes WHERE id = ?", (nid,)
            )
            if not existing:
                return nid
        raise RuntimeError("Failed to generate unique note ID")

    def create_note(
        self,
        agent_id: str,
        title: str = "",
        content: str = "",
        max_interactions: int = _NOTE_LIFETIME_CAP,
    ) -> str:
        # Issues #251/#258: clamp at the storage choke point too, so rows
        # written via the API router or older sessions cannot bypass the
        # dispatch-path input caps.
        title = _truncate_note_title(title)
        try:
            max_interactions = max(1, min(int(max_interactions), _NOTE_LIFETIME_CAP))
        except (TypeError, ValueError):
            max_interactions = 10
        note_id = self._generate_note_id()
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self._svc.execute(
            """INSERT INTO agent_notes
               (id, agent_id, title, content, max_interactions, interaction_count, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, 0, ?, ?)""",
            (note_id, agent_id, title, content, max_interactions, now, now),
        )
        return note_id

    # Issue #144: every row accessor takes an optional agent_id. When given,
    # the query is scoped with AND agent_id = ? so one agent can never
    # read/mutate another agent's rows. Callers must pass the TRUSTED acting
    # agent_id (run-loop/dispatch context), never a model-supplied value.
    def get_note(self, note_id: str, agent_id: Optional[str] = None):
        if agent_id is None:
            return self._svc.query_one(
                "SELECT * FROM agent_notes WHERE id = ?", (note_id,)
            )
        return self._svc.query_one(
            "SELECT * FROM agent_notes WHERE id = ? AND agent_id = ?",
            (note_id, agent_id),
        )

    def list_notes(self, agent_id: str) -> list:
        return self._svc.query(
            "SELECT * FROM agent_notes WHERE agent_id = ? ORDER BY created_at",
            (agent_id,),
        )

    def list_note_meta(self, agent_id: str) -> list:
        """Return only id/title per note for sync decisions (issue #292).

        ``sync_notes_tabs()`` compares ids and titles 2–3× per turn; loading
        full bodies for that is pure DB transfer. Full rows stay available
        via :meth:`list_notes` for callers that render content.
        """
        return self._svc.query(
            "SELECT id, title FROM agent_notes WHERE agent_id = ? ORDER BY created_at",
            (agent_id,),
        )

    def list_note_previews(self, agent_id: str, chars: int = 200) -> list:
        """Bounded id/title/head rows for the runtime endpoints (issue #315).

        Each row costs at most ~chars, so the operator surface never
        transfers full note bodies for a 200-char preview.
        """
        return self._svc.query(
            "SELECT id, title, substr(content, 1, ?) AS content, created_at "
            "FROM agent_notes WHERE agent_id = ? ORDER BY created_at",
            (chars, agent_id),
        )

    def batch_note_previews(
        self, agent_ids: list[str], chars: int = 200
    ) -> dict[str, list]:
        """Bounded preview rows per agent for the runtime endpoints (#315)."""
        if not agent_ids:
            return {}
        placeholders = ",".join("?" for _ in agent_ids)
        rows = self._svc.query(
            "SELECT agent_id, id, title, substr(content, 1, ?) AS content, created_at "
            f"FROM agent_notes WHERE agent_id IN ({placeholders}) ORDER BY created_at",
            [chars] + agent_ids,
        )
        grouped: dict[str, list] = {aid: [] for aid in agent_ids}
        for r in rows:
            if r["agent_id"] in grouped:
                grouped[r["agent_id"]].append(dict(r))
        return grouped

    def get_note_preview(
        self,
        note_id: str,
        agent_id: Optional[str] = None,
        max_lines: int = 12,
        max_chars: int = 1200,
    ) -> Optional[dict]:
        """Return the note head without transferring the full body (#466).

        The ``__note__`` tab renders only the first lines/chars plus totals.
        Both the totals and the head slice are computed in SQL, so a
        multi-KB body costs one short row per context rebuild. Full rows
        stay available via :meth:`get_note` / :meth:`list_notes`.
        """
        if agent_id is None:
            row = self._svc.query_one(
                "SELECT title, max_interactions, interaction_count, "
                "length(content) AS total_chars, "
                "length(content) - length(replace(content, char(10), '')) + 1 AS total_lines, "
                "substr(content, 1, ?) AS head "
                "FROM agent_notes WHERE id = ?",
                (max_chars, note_id),
            )
        else:
            row = self._svc.query_one(
                "SELECT title, max_interactions, interaction_count, "
                "length(content) AS total_chars, "
                "length(content) - length(replace(content, char(10), '')) + 1 AS total_lines, "
                "substr(content, 1, ?) AS head "
                "FROM agent_notes WHERE id = ? AND agent_id = ?",
                (max_chars, note_id, agent_id),
            )
        if row is None:
            return None
        return {
            "title": row["title"],
            "max_interactions": row["max_interactions"],
            "interaction_count": row["interaction_count"],
            "total_chars": row["total_chars"] or 0,
            "total_lines": row["total_lines"] or 0,
            "head": row["head"] or "",
        }
    def list_notes_command_payload(self, agent_id: str) -> dict:
        """Single bounded payload for the ``list_notes`` command (#457).

        Both ``AgentRunner`` and the simulator call this helper, so the full
        note bodies the ``__note__`` tab's truncation marker promises ("full
        content via list_notes") are reachable on both paths with the same
        cap, per-note truncation and total_count/truncated flags. Mirrors
        ``DiaryService.list_diary_command_payload`` (#203).
        """
        rows = self.list_notes(agent_id)
        total = len(rows)
        data = []
        for r in rows[:LIST_NOTES_COMMAND_CAP]:
            content = r["content"] or ""
            if len(content) > LIST_NOTES_CONTENT_CAP:
                content = content[:LIST_NOTES_CONTENT_CAP] + "\n...[truncated]"
            data.append({
                "note_id": r["id"],
                "title": r["title"],
                "content": content,
                "max_interactions": r["max_interactions"],
                "interaction_count": r["interaction_count"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            })
        return {
            "notes": data,
            "total_count": total,
            "truncated": total > len(data),
        }

    def batch_list_notes(self, agent_ids: list[str]) -> dict[str, list]:
        if not agent_ids:
            return {}
        placeholders = ",".join("?" for _ in agent_ids)
        rows = self._svc.query(
            f"SELECT * FROM agent_notes WHERE agent_id IN ({placeholders}) ORDER BY created_at",
            agent_ids,
        )
        grouped: dict[str, list] = {aid: [] for aid in agent_ids}
        for r in rows:
            aid = r["agent_id"]
            if aid in grouped:
                grouped[aid].append(dict(r))
        return grouped

    def update_note(
        self, note_id: str, content: str, title: Optional[str] = None,
        agent_id: Optional[str] = None,
    ) -> None:
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        scope = " AND agent_id = ?" if agent_id is not None else ""
        extra = (agent_id,) if agent_id is not None else ()
        # Issue #251: bound stored titles at the storage choke point too.
        title = _truncate_note_title(title) if title is not None else None
        if title is not None:
            self._svc.execute(
                "UPDATE agent_notes SET content = ?, title = ?, updated_at = ? WHERE id = ?" + scope,
                (content, title, now, note_id) + extra,
            )
        else:
            self._svc.execute(
                "UPDATE agent_notes SET content = ?, updated_at = ? WHERE id = ?" + scope,
                (content, now, note_id) + extra,
            )

    def delete_note(self, note_id: str, agent_id: Optional[str] = None) -> None:
        if agent_id is None:
            self._svc.execute("DELETE FROM agent_notes WHERE id = ?", (note_id,))
        else:
            self._svc.execute(
                "DELETE FROM agent_notes WHERE id = ? AND agent_id = ?",
                (note_id, agent_id),
            )

    def extend_note(
        self, note_id: str, max_interactions: int,
        agent_id: Optional[str] = None,
    ) -> None:
        # Issue #258: clamp the ceiling at the storage choke point too.
        # Issue #562: floor at 1 and fall back to 10 (not silent no-op) so a
        # poisoned REST value cannot wedge or silently kill the note.
        try:
            max_interactions = max(1, min(int(max_interactions), _NOTE_LIFETIME_CAP))
        except (TypeError, ValueError):
            max_interactions = 10
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        if agent_id is None:
            self._svc.execute(
                "UPDATE agent_notes SET max_interactions = ?, interaction_count = 0, updated_at = ? WHERE id = ?",
                (max_interactions, now, note_id),
            )
        else:
            self._svc.execute(
                "UPDATE agent_notes SET max_interactions = ?, interaction_count = 0, updated_at = ? WHERE id = ? AND agent_id = ?",
                (max_interactions, now, note_id, agent_id),
            )

    def _increment_count(        self, note_id: str, agent_id: Optional[str] = None
    ) -> None:
        if agent_id is None:
            self._svc.execute(
                "UPDATE agent_notes SET interaction_count = interaction_count + 1 WHERE id = ?",
                (note_id,),
            )
        else:
            self._svc.execute(
                "UPDATE agent_notes SET interaction_count = interaction_count + 1 WHERE id = ? AND agent_id = ?",
                (note_id, agent_id),
            )

    def _check_and_delete_expired(
        self, note_id: str, agent_id: Optional[str] = None
    ) -> bool:
        if agent_id is None:
            row = self._svc.query_one(
                "SELECT interaction_count, max_interactions FROM agent_notes WHERE id = ?",
                (note_id,),
            )
        else:
            row = self._svc.query_one(
                "SELECT interaction_count, max_interactions FROM agent_notes WHERE id = ? AND agent_id = ?",
                (note_id, agent_id),
            )
        if row is None:
            return True
        # Issue #562: tolerate legacy poisoned rows (e.g. "oops" written
        # via REST before validation) with the default instead of wedging
        # every context rebuild. New writes are validated at the router.
        try:
            max_int = max(1, int(row["max_interactions"] or 10))
        except (TypeError, ValueError):
            max_int = 10
        try:
            count = int(row["interaction_count"] or 0)
        except (TypeError, ValueError):
            count = 0
        if count >= max_int:
            self.delete_note(note_id, agent_id)
            return True
        return False

    def tick_note_lifetimes(
        self, note_ids: list[str], agent_id: Optional[str] = None
    ) -> set[str]:
        """Tick many note lifetimes in two statements; return expired ids (#555).

        One ``UPDATE`` increments every owned row, one ``SELECT`` reads the
        expiry state — instead of two statements per open ``__note__`` tab.
        Owner scoping (#144) is preserved. A note open in several tabs ticks
        once (ids are deduped), so countdowns decrease by exactly one.
        """
        ids = sorted({n for n in note_ids if n})
        if not ids:
            return set()
        ph = ",".join("?" for _ in ids)
        if agent_id is None:
            self._svc.execute(
                f"UPDATE agent_notes SET interaction_count = interaction_count + 1 WHERE id IN ({ph})",
                ids,
            )
            rows = self._svc.query(
                f"SELECT id, interaction_count, max_interactions FROM agent_notes WHERE id IN ({ph})",
                ids,
            )
        else:
            self._svc.execute(
                f"UPDATE agent_notes SET interaction_count = interaction_count + 1 WHERE id IN ({ph}) AND agent_id = ?",
                ids + [agent_id],
            )
            rows = self._svc.query(
                f"SELECT id, interaction_count, max_interactions FROM agent_notes WHERE id IN ({ph}) AND agent_id = ?",
                ids + [agent_id],
            )
        # A missing row (deleted/foreign id) counts as expired, as before.
        seen = set()
        expired = set(ids)
        for row in rows:
            seen.add(row["id"])
            max_int = int(row["max_interactions"] or 10)
            count = int(row["interaction_count"] or 0)
            if count < max_int:
                expired.discard(row["id"])
            else:
                self.delete_note(row["id"], agent_id)
        return expired

    def cleanup_expired(self, agent_id: str) -> list[str]:
        rows = self._svc.query(
            "SELECT id FROM agent_notes WHERE agent_id = ? AND interaction_count >= max_interactions",
            (agent_id,),
        )
        deleted = []
        for row in rows:
            nid = row["id"]
            self._svc.execute("DELETE FROM agent_notes WHERE id = ?", (nid,))
            deleted.append(nid)
        return deleted


class NotesCommandHandler(AppHandler):
    def generate_interface(
        self,
        params: dict,
        tab_label: Optional[str] = None,
    ) -> str:
        label = f" ({tab_label})" if tab_label else ""
        # Issue #140: this default-on persistent tab re-rendered a ~800-char
        # static help paragraph on every context rebuild. Fold it into one
        # compact command line (same style as #150's NoteTabHandler). The JSON
        # strings are kept byte-identical to the previous forms so the shared
        # simulator/runner brace parser sees the exact same command protocol.
        lines = [
            f"[Notes]{label}",
            "  Hint: It is suggested to open a note every interaction to log what you are thinking now.",
            '  Commands: create_note {"command": "create_note", "title": "...", "content": "..."} | '
            'edit_note {"command": "edit_note", "note_id": "...", "content": "..."} | '
            'reset_note_lifetime {"command": "reset_note_lifetime", "note_id": "...", "max_interactions": <number>} | '
            'delete_note {"command": "delete_note", "note_id": "..."}',
        ]
        return "\n".join(lines)

    def execute(self, params: dict) -> dict:
        return {"success": True, "type": "notes_command"}


class NoteTabHandler(AppHandler):
    def __init__(self, notes_manager: NotesManager):
        self._notes_manager = notes_manager

    def generate_interface(
        self,
        params: dict,
        tab_label: Optional[str] = None,
    ) -> str:
        note_id = params.get("note_id", "")
        if not note_id:
            return "[Note]\n\n  (no note specified)"

        # Issue #144: scope the render to the tab owner's agent_id (stamped
        # into tab params by the trusted open paths). A foreign note_id
        # renders as removed instead of leaking the other agent's body.
        # Tabs created before this fix carry no agent_id and keep the legacy
        # unscoped read (their tab list is already per-agent).
        owner = params.get("agent_id")
        # Issue #466: the tab renders only a bounded head — read it (plus
        # SQL-computed totals) instead of the whole note body.
        # E11b sweep: the two caps are env-overridable per server process.
        max_lines = _note_tab_max_lines()
        max_chars = _note_tab_max_chars()
        row = (self._notes_manager.get_note_preview(
            note_id, owner,
            max_lines, max_chars,
        ) if owner else self._notes_manager.get_note_preview(
            note_id, None,
            max_lines, max_chars,
        ))
        if row is None:
            return "[Note]\n\n  (this note has been removed)"

        title = _truncate_note_title(row["title"]) or "untitled"
        content = row.get("head") or row.get("content") or "(empty)"
        # Issue #562: tolerate legacy poisoned rows (e.g. "oops" written
        # via REST before validation) with the default instead of wedging
        # every context rebuild. New writes are validated at the router.
        try:
            max_int = max(1, int(row["max_interactions"] or 10))
        except (TypeError, ValueError):
            max_int = 10
        try:
            count = int(row["interaction_count"] or 0)
        except (TypeError, ValueError):
            count = 0
        remaining = max_int - count

        # Issue #199: render only a bounded preview of the body. Notes are
        # edited wholesale (not append-only like the diary), so keep the head
        # and surface the full size when the body was cut. Storage and
        # list_notes / agent_notes still expose the complete content.
        all_lines = content.split("\n")
        total_lines = len(all_lines)
        total_chars = len(content)
        if row["head"]:
            # Full body behind the preview: trust the SQL totals, not the
            # head slice (a long first line can make the head shorter than
            # the window it was cut from).
            total_lines = row["total_lines"]
            total_chars = row["total_chars"]
        preview = "\n".join(all_lines[:max_lines])
        if len(preview) > max_chars:
            preview = preview[:max_chars]

        lines = [
            f"[Note: {title}]",
            f"  ID: {note_id}",
            "",
        ]
        if total_lines > max_lines or total_chars > max_chars:
            lines.append(
                f"  ... (note truncated: {total_lines} lines, {total_chars} chars "
                f"total; full content via list_notes)"
            )
        for line in preview.split("\n"):
            lines.append(f"  {line}")
        # Issue #199: the old static prose block and three full templates
        # repeated this tab's own note_id four times on every context rebuild.
        # Keep the live lifetime/delete state in one short line and the command
        # forms in one compact line. JSON stays byte-compatible with the shared
        # simulator/runner parser; the ID is read from the `ID:` line above.
        lines.extend([
            "",
            f"  \u23f3 {remaining} interactions left; closing deletes",
            '  Commands: edit_note {"command":"edit_note","note_id":"<ID above>","content":"..."} | '
            'reset_note_lifetime {"command":"reset_note_lifetime","note_id":"<ID above>","max_interactions":<number>} | '
            'delete_note {"command":"delete_note","note_id":"<ID above>"}',
        ])

        return "\n".join(lines)

    def execute(self, params: dict) -> dict:
        return {"success": True, "type": "note_tab"}
