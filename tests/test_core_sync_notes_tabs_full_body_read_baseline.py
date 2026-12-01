"""``sync_notes_tabs()`` loads every note's full body just to compare IDs (#292).

``NotesManager.list_notes()`` is ``SELECT * FROM agent_notes`` — it includes the
unbounded ``content`` column. ``AppTabManager.sync_notes_tabs`` uses only
``note["id"]`` and ``note["title"]`` to decide whether a ``__note__`` tab must
be opened, so the fetched body is materialized and thrown away. The sync runs
from ``advance_turn()`` and again from ``get_agent_context()`` on every turn (a
third time when commands mutated state), so an N-note world of size S costs
2-3 x (N x S) characters of DB transfer per turn purely to compare IDs. That
data never reaches the context, so the context budget cannot help.

Observation smokes: structural facts only (full bodies are returned by the
sync's read, and the read repeats once per turn boundary), never note wording,
ids or timestamps. The waste is pinned as a KNOWN BASELINE so a fix that adds a
meta-only accessor flips these assertions.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from log_service import DbLogHandler

SENTINEL = "NOTE-BODY-SENTINEL-292"
BIG_BODY = SENTINEL + "-" + ("B" * 40000)


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (shared harness artifact)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def _spy_list_notes(monkeypatch, notes_manager, rows_seen):
    """Capture every full-body SELECT * the sync path pulls from NotesManager."""
    original = notes_manager.list_notes

    def spy(agent_id, *args, **kwargs):
        rows = original(agent_id, *args, **kwargs)
        rows_seen.append(rows)
        return rows

    monkeypatch.setattr(notes_manager, "list_notes", spy)


def _spy_meta(monkeypatch, notes_manager, meta_seen):
    """Capture every meta-only (id/title) sync read."""
    original = notes_manager.list_note_meta

    def spy(agent_id, *args, **kwargs):
        rows = original(agent_id, *args, **kwargs)
        meta_seen.append(rows)
        return rows

    monkeypatch.setattr(notes_manager, "list_note_meta", spy)


def test_sync_materializes_full_note_bodies_it_never_uses(monkeypatch) -> None:
    """FIXED (#292): the sync reads id/title only — no full body is fetched.

    The meta-only accessor feeds the open/close decision; the tab still
    opens with the title, and no SELECT * result is pulled.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            nm = services["notes_manager"]
            note_id = nm.create_note(aid, title="big", content=BIG_BODY,
                                     max_interactions=100)

            rows_seen: list[list] = []
            meta_seen: list[list] = []
            _spy_list_notes(monkeypatch, nm, rows_seen)
            _spy_meta(monkeypatch, nm, meta_seen)
            mgr = services["app_tab_mgr"]
            mgr.sync_notes_tabs(aid, nm)

            assert rows_seen == []
            assert len(meta_seen) == 1
            mine = [r for r in meta_seen[0] if r["id"] == note_id]
            assert len(mine) == 1
            assert "content" not in mine[0]

            # Control: the tab still opens with the title; the body was never
            # needed for that decision.
            tabs = [t for t in mgr.list_open_apps(aid) if t.app_id == "__note__"]
            assert any(t.tab_label == "big" for t in tabs)
        finally:
            stop_services(services)


def test_full_note_body_is_read_again_at_each_turn_boundary(monkeypatch) -> None:
    """FIXED (#292): both turn paths use the meta-only read.

    ``advance_turn`` and ``get_agent_context`` each sync once via
    ``list_note_meta``; no full-body SELECT happens on an idle turn.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            nm = services["notes_manager"]
            note_id = nm.create_note(aid, title="big", content=BIG_BODY,
                                     max_interactions=100)

            rows_seen: list[list] = []
            meta_seen: list[list] = []
            _spy_list_notes(monkeypatch, nm, rows_seen)
            _spy_meta(monkeypatch, nm, meta_seen)
            mgr = services["app_tab_mgr"]
            mgr.advance_turn(aid, notes_manager=nm)
            mgr.get_agent_context(aid, notes_manager=nm)

            assert rows_seen == []
            assert len(meta_seen) == 2
            assert all(
                any(r["id"] == note_id for r in rows)
                for rows in meta_seen
            )
        finally:
            stop_services(services)
