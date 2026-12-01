"""Regression (#280): shared SHORTCUTS observation commands run on both paths.

``core/agent/command_input.SHORTCUTS`` advertises ``list_tabs``/``list_apps``/
``context``/``help`` (and ``quit``/``exit``) and ``normalize_item`` rewrites
them on both paths. The simulator executed them; the runner left the raw block
in ``response`` and persisted it as a free-form assistant past action. Both
paths now consume the shortcut and record the same compact acknowledgement.

Observation only: result presence, row counts and JSON key sets — never
rendered context text, ids or timestamps.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

# shortcut key -> canonical command emitted by normalize_item
SHORTCUTS = {
    "list_tabs": "tabs",
    "context": "context",
    "list_apps": "apps",
    "help": "help",
}


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def _runner(services: dict) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=None,
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _assistant_rows(services: dict, aid: str) -> list:
    return [json.loads(r.content) for r in
            services["past_actions_svc"].get_recent_actions(aid, 100)
            if r.role == "assistant"]


@pytest.mark.parametrize("key,command", SHORTCUTS.items())
def test_both_paths_consume_the_shortcut_and_record_the_same_marker(key: str,
                                                                   command: str) -> None:
    turn = '{"' + key + '":1}'
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()

            aid_sim = services["agent_mgr"].create_agent(name=f"sim-{key}").agent_id
            sim_results = dispatch(services, aid_sim, turn)
            sim_rows = _assistant_rows(services, aid_sim)

            aid_run = services["agent_mgr"].create_agent(name=f"run-{key}").agent_id
            agent = services["agent_mgr"].get_agent(aid_run)
            response, _wait, visible, _only = _runner(services)._handle_commands_in_order(
                turn, agent, aid_run)
            run_rows = _assistant_rows(services, aid_run)

            assert response.strip() == ""
            if command != "quit":
                assert [r for r in visible if r.get("command") == command]
                assert [r for r in sim_results
                        if r.get("command") == command
                        or r.get("type") == command
                        or (command == "context" and r.get("type") == "context")]
                assert len(sim_rows) == len(run_rows) == 1
                assert set(sim_rows[0]) == set(run_rows[0])
                assert not any(turn in json.dumps(r) for r in sim_rows + run_rows)
        finally:
            stop_services(services)


def test_quit_shortcut_is_consumed_on_both_paths() -> None:
    turn = '{"quit":1}'
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            aid_sim = services["agent_mgr"].create_agent(name="sim-quit").agent_id
            sim_results = dispatch(services, aid_sim, turn)
            assert [r for r in sim_results if r.get("type") == "quit"]

            aid_run = services["agent_mgr"].create_agent(name="run-quit").agent_id
            agent = services["agent_mgr"].get_agent(aid_run)
            response, _wait, visible, _only = _runner(services)._handle_commands_in_order(
                turn, agent, aid_run)
            assert response.strip() == ""
            assert visible == []
            assert not any(turn in r.content for r in
                           services["past_actions_svc"].get_recent_actions(aid_run, 50))
        finally:
            stop_services(services)
