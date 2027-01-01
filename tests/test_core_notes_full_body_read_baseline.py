"""``__note__`` tabs re-read each note's full unbounded body to render a 1.2 KB head (#466).

``NotesManager.get_note`` (``core/notes/notes_handler.py:78-86``) is a bare
``SELECT * FROM agent_notes`` with no column projection, and
``NoteTabHandler.generate_interface`` (``:231-291``) calls it on every rebuild,
copies the whole ``content`` column, splits it and keeps only 12 lines / 1200
chars. ``__note__`` is a system tab excluded from the per-turn render cache, so
``refresh_interface`` never serves a cached render; the runner builds context
twice per turn. The render cap (#113/#199) bounds only the *output* — the full
body is still fetched and split every time.

Observation smokes, no real DB/network and no wording snapshots: structural
facts (``SELECT *``, the full-column copy, the absent meta-only helper) plus
functional stand-ins showing every render fetches the whole 20 KB body while at
most a bounded head reaches the interface. Pinned as a KNOWN BASELINE (agent.md:
observe, don't assert) so a projected, SQL-side preview read flips these facts.
No core/app edits.
"""

from __future__ import annotations

import inspect

from app_check import ROOT  # noqa: F401  -- puts ROOT on sys.path

from core.notes.notes_handler import NoteTabHandler, NotesManager

AGENT = "agent-466"
NOTE_ID = "n466"
AFTER_CUT = "ANCHOR-ONLY-IN-THE-FULL-BODY"
# One very long first line: the 1200-char preview cut lands before the anchor,
# so the marker is fetched from the DB but never reaches the rendered head.
BIG = "X" * 200000 + AFTER_CUT
ROW = {
    "id": NOTE_ID,
    "agent_id": AGENT,
    "title": "i466",
    "content": BIG,
    "max_interactions": 10,
    "interaction_count": 0,
    "created_at": "2000-01-02T00:00:00+00:00",
    "updated_at": "2000-01-02T00:00:00+00:00",
    # Preview row extras the renderer trusts for the truncation marker.
    "head": BIG[:64001],
    "total_lines": BIG.count("\n") + 1,
    "total_chars": len(BIG),
}


class _RecordingDb:
    """Recording stand-in for SecureDbService.query_one."""

    def __init__(self) -> None:
        self.queries: list[tuple[str, tuple]] = []

    def query_one(self, sql: str, params: tuple = ()) -> dict:
        self.queries.append((sql, tuple(params)))
        return dict(ROW)


class _RecordingManager:
    """Stand-in for NotesManager preview reads that records every render fetch."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.db = _RecordingDb()

    def get_note(self, note_id: str, agent_id: str | None = None) -> dict:
        self.calls.append((note_id, agent_id))
        return self.db.query_one(
            "SELECT * FROM agent_notes WHERE id = ?",
            (note_id,) if agent_id is None else (note_id, agent_id),
        )

    def get_note_preview(self, note_id: str, agent_id: str | None = None,
                        max_lines=None, max_chars=None) -> dict:
        return self.get_note(note_id, agent_id)


def test_get_note_selects_star_and_materializes_the_full_body_known_baseline() -> None:
    """KNOWN BASELINE (#466): SELECT * copies the whole 20 KB body, no substr."""
    db = _RecordingDb()
    mgr = NotesManager.__new__(NotesManager)
    mgr._svc = db  # type: ignore[assignment]

    row = mgr.get_note(NOTE_ID, AGENT)

    sql, params = db.queries[0]
    assert "SELECT * FROM agent_notes" in sql
    assert "substr" not in sql and "instr" not in sql  # no SQL-side projection
    assert params == (NOTE_ID, AGENT)
    assert row["content"] == BIG  # the entire body was fetched, not a head
    assert len(row["content"]) > 1200


def test_renderer_uses_the_bounded_preview_helper_fix() -> None:
    """FIXED (#466): generate_interface reads the bounded preview, not the full body."""
    src = inspect.getsource(NoteTabHandler.generate_interface)
    assert "get_note_preview(" in src
    assert "_note_tab_max_lines()" in src and "_note_tab_max_chars()" in src
    assert hasattr(NotesManager, "get_note_preview")


def test_every_render_shows_a_generous_but_bounded_head_fix() -> None:
    """FIXED (#466): renders up to the generous cap, never the whole 200 KB body."""
    from core.notes.notes_handler import _NOTE_TAB_MAX_CHARS

    mgr = _RecordingManager()
    handler = NoteTabHandler(mgr)  # type: ignore[arg-type]
    params = {"note_id": NOTE_ID, "agent_id": AGENT}

    rendered1 = handler.generate_interface(params)
    rendered2 = handler.generate_interface(params)

    assert mgr.calls == [(NOTE_ID, AGENT), (NOTE_ID, AGENT)]
    assert len(mgr.db.queries) == 2

    assert "note truncated" in rendered1
    assert AFTER_CUT not in rendered1
    assert rendered1 == rendered2

    body_lines = [ln for ln in rendered1.splitlines() if ln.startswith("  ") and "X" in ln]
    joined = "\n".join(body_lines)
    assert len(joined) <= _NOTE_TAB_MAX_CHARS + 8  # a few chars for line prefixes


def test_short_note_is_not_truncated_and_renders_losslessly() -> None:
    """A short body renders in full with no marker."""
    short = dict(ROW, content="line one\nline two", head="line one\nline two",
                 total_lines=2, total_chars=17)

    class _ShortManager:
        def get_note_preview(self, note_id: str, agent_id: str | None = None,
                            max_lines=None, max_chars=None) -> dict:
            return dict(short)

    rendered = NoteTabHandler(_ShortManager()).generate_interface(  # type: ignore[arg-type]
        {"note_id": NOTE_ID, "agent_id": AGENT}
    )
    assert "line one" in rendered and "line two" in rendered
    assert "note truncated" not in rendered
