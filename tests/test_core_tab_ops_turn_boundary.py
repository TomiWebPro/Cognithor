"""core/app/app_manager.py tab-ops turn-boundary gaps.

Siblings cover the open/execute/close loop, bulk close and per-turn note-tab
sync/expiry. Two contracts of ``advance_turn`` are not directly observed
anywhere: it clears the per-turn interface render cache (so a human stepping to
the next turn sees freshly rendered state, not a cached prior-turn render), and
it is a safe no-op for note state when no notes manager is supplied.

Only tab/cache state is observed — never rendered message wording.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from log_service import DbLogHandler

APP = "list_directory"


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (harness artifact, see sibling files)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def test_advance_turn_clears_render_cache_at_turn_boundary() -> None:
    """A render cached during a turn is dropped at the next turn boundary."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            mgr = services["app_tab_mgr"]
            mgr.open_app(agent_id, APP, tab_label="A", params={"path": str(tmp)})
            mgr.get_agent_context(agent_id)  # populates the render cache

            before = set(mgr._interface_cache)
            assert before, "expected a seed render from get_agent_context"

            mgr.advance_turn(agent_id)  # no notes manager: still a turn boundary
            assert mgr._interface_cache == {}

            mgr.get_agent_context(agent_id)  # next turn repopulates from live state
            assert set(mgr._interface_cache)
        finally:
            stop_services(services)


def test_advance_turn_without_notes_manager_leaves_note_tabs_untouched() -> None:
    """No notes manager means no note-tab sync or expiry — the call is a no-op."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            notes = services["notes_manager"]
            notes.create_note(agent_id, title="Unsynced", content="body", max_interactions=3)
            mgr = services["app_tab_mgr"]

            mgr.advance_turn(agent_id)  # notes_manager omitted
            assert not [t for t in mgr.list_open_apps(agent_id) if t.app_id == "__note__"]

            mgr.advance_turn(agent_id, notes_manager=notes)
            assert len([t for t in mgr.list_open_apps(agent_id) if t.app_id == "__note__"]) == 1
        finally:
            stop_services(services)
