"""Corrupt ``__note__`` tab params crash every turn boundary (#294).

``AppTabManager.sync_notes_tabs`` and ``_increment_note_counts`` call
``json.loads(tab.params)`` unguarded, while every other per-turn param reader in
the manager uses ``_get_params_dict`` (which returns ``{}`` on bad JSON). A
single corrupt ``__note__`` tab therefore raises ``json.JSONDecodeError`` out of
both ``advance_turn`` and ``get_agent_context`` — the paths both the production
runner and the human simulator drive on every turn. No command can recover,
because the context is never rebuilt and the offending tab is never reached.

Observation smokes: structural facts only (which per-turn call raises, and that
the crash repeats with the corrupt row still in place), never note wording,
ids or timestamps. The crash is pinned as a KNOWN BASELINE so a guarded-accessor
fix flips these assertions.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from log_service import DbLogHandler

BAD_PARAMS = "{not-json"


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


def _corrupt_note_tab(services: dict, agent_id: str) -> None:
    """Create one valid note tab, then corrupt only its stored params blob."""
    mgr = services["app_tab_mgr"]
    note_id = services["notes_manager"].create_note(
        agent_id, "T", "body", max_interactions=100
    )
    tab_id, _ = mgr.open_app(
        agent_id, "__note__", params={"note_id": note_id}, is_persistent=False
    )
    mgr._svc.execute(
        "UPDATE agent_open_apps SET params = ? WHERE id = ?", (BAD_PARAMS, tab_id)
    )


def test_each_per_turn_note_reader_raises_on_corrupt_params() -> None:
    """FIXED (#294): all three per-turn calls tolerate the corrupt blob.

    Both note readers use ``_get_params_dict`` now, so the corrupt tab falls
    back to empty params: the note id never resolves, no lifetime is ticked,
    and the turn completes.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            _corrupt_note_tab(services, agent_id)
            mgr = services["app_tab_mgr"]
            nm = services["notes_manager"]

            mgr.sync_notes_tabs(agent_id, nm)
            # The corrupt tab resolves to no note id; sync re-opens the note's
            # tab, so the tick proceeds through the fresh tab.
            assert mgr._increment_note_counts(agent_id, nm) is True
            context = mgr.get_agent_context(agent_id, notes_manager=nm)
            assert isinstance(context, str) and context
        finally:
            stop_services(services)


def test_crash_repeats_on_every_turn_with_no_self_healing() -> None:
    """FIXED (#294): the corrupt tab no longer wedges the turn boundary."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            _corrupt_note_tab(services, agent_id)
            mgr = services["app_tab_mgr"]
            nm = services["notes_manager"]

            for _ in range(2):
                mgr.advance_turn(agent_id, notes_manager=nm)
                context = mgr.get_agent_context(agent_id, notes_manager=nm)
                assert isinstance(context, str) and context

            note_tabs = [t for t in mgr.list_open_apps(agent_id)
                         if t.app_id == "__note__"]
            assert any(t.params == BAD_PARAMS for t in note_tabs)
        finally:
            stop_services(services)


def test_valid_note_params_complete_a_turn() -> None:
    """Control: the same per-turn calls succeed when the params are valid JSON."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            nm = services["notes_manager"]
            note_id = nm.create_note(agent_id, "T", "body", max_interactions=100)
            mgr.open_app(
                agent_id, "__note__", params={"note_id": note_id},
                is_persistent=False,
            )

            mgr.sync_notes_tabs(agent_id, nm)
            mgr._increment_note_counts(agent_id, nm)
            context = mgr.get_agent_context(agent_id, notes_manager=nm)
            assert isinstance(context, str) and context
        finally:
            stop_services(services)
