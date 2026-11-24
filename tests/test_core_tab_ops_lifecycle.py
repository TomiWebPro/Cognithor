"""core/app/app_manager.py tab-ops lifecycle gaps.

The sibling tab files cover open -> execute -> close, bulk close, denied opens,
owner scoping and the compare-before-write guard. This file observes three
remaining state contracts of the same manager: per-turn note-tab sync/expiry,
owner-grouped batch tab reads, and render-cache invalidation on bulk close.

Observations are state only (which tab rows exist, their owners, cache entries),
never the wording of rendered interfaces or logs.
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
    """Detach accumulated root DbLogHandlers (harness artifact, see sibling file)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def _note_tab_count(mgr, agent_id: str) -> int:
    return len([
        t for t in mgr.list_open_apps(agent_id) if t.app_id == "__note__"
    ])


def test_advance_turn_syncs_new_note_tab_then_expires_it() -> None:
    """A note created outside the command path gets a tab, which closes on expiry.

    advance_turn is the single per-interaction boundary: it must add a tab for a
    note that has no one yet, tick the interaction cap, and drop the tab when the
    note expires — without a context render driving the mutation.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            note_id = services["notes_manager"].create_note(
                agent_id, title="Counted", content="body", max_interactions=3,
            )
            counts = []
            for _ in range(4):
                mgr.advance_turn(agent_id, notes_manager=services["notes_manager"])
                counts.append(_note_tab_count(mgr, agent_id))

            assert counts == [1, 1, 0, 0]
            assert services["notes_manager"].get_note(note_id, agent_id) is None
        finally:
            stop_services(services)


def test_batch_list_open_apps_groups_and_scopes_by_owner() -> None:
    """One batched read returns each agent only its own tabs (and handles empty)."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            other = services["agent_mgr"].create_agent(name="batch-other").agent_id
            mgr = services["app_tab_mgr"]
            mgr.get_agent_context(agent_id)
            mgr.get_agent_context(other)

            grouped = mgr.batch_list_open_apps([agent_id, other])
            assert set(grouped) == {agent_id, other}
            assert {t.app_id for t in grouped[agent_id]} == {
                t.app_id for t in mgr.list_open_apps(agent_id)
            }
            assert {t.app_id for t in grouped[other]} == {
                t.app_id for t in mgr.list_open_apps(other)
            }
            assert all(
                t.agent_id == owner
                for owner, records in grouped.items()
                for t in records
            )

            assert mgr.batch_list_open_apps([]) == {}
            assert mgr.batch_list_open_apps(["unknown-agent"]) == {"unknown-agent": []}
        finally:
            stop_services(services)


def test_close_tabs_by_app_invalidates_render_cache() -> None:
    """Bulk-closing one app drops only its tabs and their cached renders."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            mgr = services["app_tab_mgr"]
            mgr.get_agent_context(agent_id)  # seed persistent system tabs
            persistent = {t.id for t in mgr.list_open_apps(agent_id) if t.is_persistent}

            tab_ids = [
                mgr.open_app(agent_id, APP, tab_label=label, params={"path": tmp})[0]
                for label in ("A", "B")
            ]
            assert all(tid in mgr._interface_cache for tid in tab_ids)

            mgr.close_tabs_by_app(agent_id, APP)

            assert all(
                mgr.get_open_app(tid, agent_id=agent_id) is None for tid in tab_ids
            )
            assert all(tid not in mgr._interface_cache for tid in tab_ids)
            assert persistent <= {t.id for t in mgr.list_open_apps(agent_id)}
        finally:
            stop_services(services)
