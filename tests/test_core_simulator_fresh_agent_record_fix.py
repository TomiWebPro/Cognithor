"""Regression (#363): the simulator always dispatches the authoritative agent.

The REPL caches the ``AgentRecord`` it selected. ``_dispatch`` now resolves one
fresh record from ``agent_mgr`` before flags, permissions, time advance, context
persistence or command handling, and fails closed when the agent no longer
exists. External updates and deletion therefore behave like production.

Observation only: structural world state (context tab presence, stored cap,
notes/tabs/past actions), never rendered wording snapshots.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from log_service import DbLogHandler
from sim_agent_service.simulator import _dispatch

DIARY_SENTINEL = "STALE-CACHE-SENTINEL"


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def _context_of(results: list[dict]) -> str:
    return next(r["content"] for r in results if r.get("type") == "context")


def test_external_visibility_update_is_honored() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            agent = services["agent_mgr"].create_agent(name="stale-flags")
            aid = agent.agent_id
            services["diary_svc"].append_diary(aid, DIARY_SENTINEL)
            cached = services["agent_mgr"].get_agent(aid)  # REPL's copy

            services["agent_mgr"].update_agent(aid, show_diary=False)

            content = _context_of(
                _dispatch('{"command":"context"}', services, aid, agent=cached))
            assert "[Diary]" not in content
            assert DIARY_SENTINEL not in content
        finally:
            stop_services(services)


def test_deleted_agent_fails_closed_with_no_ghost_state() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            agent = services["agent_mgr"].create_agent(name="stale-deleted")
            aid = agent.agent_id
            cached = services["agent_mgr"].get_agent(aid)  # REPL's copy
            services["agent_mgr"].delete_agent(aid)

            results = _dispatch(
                json.dumps({"command": "create_note", "title": "t",
                            "content": "c"}),
                services, aid, agent=cached)

            assert [r["data"]["error"] for r in results
                    if r.get("type") == "error"] == [f"Agent not found: {aid}"]
            assert not [r for r in results if r.get("type") == "result"]
            # Zero ghost state: no note, no tab, no past action.
            assert services["notes_manager"].list_notes(aid) == []
            assert services["app_tab_mgr"].list_open_apps(aid) == []
            assert services["past_actions_svc"].get_recent_actions(aid, 50) == []
        finally:
            stop_services(services)


def test_in_turn_config_updates_the_fresh_record() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            agent = services["agent_mgr"].create_agent(
                name="stale-config",
                agent_can_change_max_past_actions=True,
                max_past_actions=15)
            aid = agent.agent_id
            cached = services["agent_mgr"].get_agent(aid)

            results = _dispatch(
                json.dumps({"command": "config", "max_past_actions": 10}),
                services, aid, agent=cached)

            assert [r for r in results
                    if r.get("type") == "result" and r.get("command") == "config"]
            assert services["agent_mgr"].get_agent(aid).max_past_actions == 10
        finally:
            stop_services(services)
