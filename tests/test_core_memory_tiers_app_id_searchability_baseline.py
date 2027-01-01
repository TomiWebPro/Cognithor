"""A past action's displayed ``app_id`` is searchable through memory (#423).

agent.md testing rule 1 says observe what the agent sees. The
``__past_actions__`` tab renders a row's ``app_id`` as a role-label suffix, and
``AppHandlerContext.get_memory_tiers("past_actions")`` includes it in the
``searchable_text`` element that ``memory_search`` matches against. The file
keeps its original name.

Observations are structural — command-token presence in a tier field — never
rendered wording, ids or timestamps.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, result_of, stop_services
from core.app.app_manager import AppHandlerContext
from log_service import DbLogHandler

APP = "write_to_file"
TITLE = "UniqueTitle"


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


def _context(services: dict) -> AppHandlerContext:
    return AppHandlerContext(
        agent_app_mgr=services["agent_app_mgr"],
        app_tab_mgr=services["app_tab_mgr"],
    )


def _record_execute(services: dict, aid: str, tmp: Path) -> None:
    """Drive a real app execute — the same outcome recording a human observes."""
    install_app(services, aid, APP)
    target = tmp / "memo.txt"
    outcome = result_of(dispatch(services, aid, {
        "command": "execute",
        "app_id": APP,
        "action": {"filePath": str(target), "content": "alpha\n"},
    }), "execute")
    assert outcome["success"] is True
    assert target.exists()


def test_past_action_label_displays_the_dispatched_app_id() -> None:
    """Control: the tag the human sees reaches the sanctioned memory tier."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            _record_execute(services, aid, Path(tmp))

            tiers = _context(services).get_memory_tiers(aid, "past_actions")
            labelled = [row for row in tiers if APP in row[0].lower()]
            assert labelled
        finally:
            stop_services(services)


def test_past_action_searchable_text_includes_displayed_app_id() -> None:
    """#423: ``memory_search`` can find what the tab displayed."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            _record_execute(services, aid, Path(tmp))

            tiers = _context(services).get_memory_tiers(aid, "past_actions")
            labelled = [row for row in tiers if APP in row[0].lower()]
            assert labelled
            assert all(APP in row[1].lower() for row in labelled)

            # Control: a note's displayed title is searchable too.
            services["notes_manager"].create_note(aid, TITLE, "note body", 5)
            note_tiers = _context(services).get_memory_tiers(aid, "notes")
            assert any(TITLE.lower() in row[1].lower() for row in note_tiers)
        finally:
            stop_services(services)
