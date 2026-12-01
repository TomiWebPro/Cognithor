"""``show_notes=False`` still feeds every note body to the model (#256).

agent.md Testing rule 3 makes the shared context builder the contract: runner
and simulator both call ``AppTabManager.get_agent_context``. Issue #096 fixed
the simulator's *flag propagation*, and ``ensure_persistent_tabs`` hides the
aggregate ``__notes__`` tab when ``show_notes=False`` — but
``get_agent_context`` then unconditionally calls ``sync_notes_tabs``, which
re-opens one ``__note__`` tab per stored note. ``NoteTabHandler`` renders the
full body in each, so a hidden note tier still pays every note body into every
rebuilt context (open issue #256).

These are observation smokes: structural facts only (presence of the
``__notes__`` / ``__note__`` tabs and the sentinel in the rebuilt context),
never rendered wording, ids or timestamps. The leak is pinned as a KNOWN
BASELINE so a core fix that gates ``sync_notes_tabs`` on the flag can flip the
last assertion.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from log_service import DbLogHandler

SENTINEL = "SHOW-NOTES-SENTINEL-256"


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


def _context(services: dict, agent_id: str, show_notes: bool) -> str:
    return services["app_tab_mgr"].get_agent_context(
        agent_id, notes_manager=services["notes_manager"],
        show_notes=show_notes,
    )


def _persistent_app_ids(services: dict, agent_id: str) -> list[str]:
    return [t.app_id for t in services["app_tab_mgr"].list_open_apps(agent_id)
            if t.is_persistent]


def _note_tab_count(services: dict, agent_id: str) -> int:
    return sum(1 for t in services["app_tab_mgr"].list_open_apps(agent_id)
               if t.app_id == "__note__")


def _seed_note(services: dict, agent_id: str) -> None:
    dispatch(services, agent_id, {
        "command": "create_note", "title": "hidden-tier", "content": SENTINEL,
    })


def test_visible_notes_render_the_note_body() -> None:
    """Control: the default (visible) tier renders the note body and its tab."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            aid = services["agent_mgr"].create_agent(name="notes-visible").agent_id
            _seed_note(services, aid)

            context = _context(services, aid, show_notes=True)
            assert "__notes__" in _persistent_app_ids(services, aid)
            assert _note_tab_count(services, aid) == 1
            assert SENTINEL in context
        finally:
            stop_services(services)


def test_hidden_notes_flag_drops_aggregate_tab_but_keeps_note_bodies() -> None:
    """FIXED (#256): the flag hides ``__notes__`` and per-note ``__note__`` tabs.

    Gating ``sync_notes_tabs`` on ``show_notes`` (and deleting existing
    ``__note__`` tabs) drops the sentinel from the rebuilt context.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            aid = services["agent_mgr"].create_agent(name="notes-hidden").agent_id
            # Seed storage directly (no user command echo in history), so any
            # sentinel in the rebuilt context must come from the note tier.
            services["notes_manager"].create_note(
                aid, title="hidden-tier", content=SENTINEL)

            # The visibility flag reaches the aggregate persistent tab...
            context = _context(services, aid, show_notes=False)
            assert "__notes__" not in _persistent_app_ids(services, aid)

            # ...and the per-note tabs are deleted, so the body is gone too.
            assert _note_tab_count(services, aid) == 0
            assert "[Note:" not in context
            assert SENTINEL not in context
        finally:
            stop_services(services)
