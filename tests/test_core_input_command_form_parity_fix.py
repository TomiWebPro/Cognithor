"""Regression (#317): the command-less ``input`` form runs on both paths.

A JSON object with no ``command`` field is the simulator's advertised "agent
receives input" form. Production ``AgentRunner`` used to skip it as an
unrecognized command, leaving the raw object in ``response`` (persisted by
``run()`` as an assistant past action). Both paths now build the same
observation payload and persist the same compact acknowledgement.

Observation only: structural key sets / status, never rebuilt-context wording.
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

TURNS = [
    {"input": "hello world"},
    {"input": 5},
    {"input": {"nested": True}},
]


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
            services["past_actions_svc"].get_recent_actions(aid, 50)
            if r.role == "assistant"]


@pytest.mark.parametrize("item", TURNS)
def test_simulator_and_runner_agree_on_the_input_observation(item) -> None:
    raw = json.dumps(item)
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()

            aid_sim = services["agent_mgr"].create_agent(name="sim-input").agent_id
            sim_results = dispatch(services, aid_sim, raw)
            sim_observed = [r for r in sim_results if r.get("status") == "received"]
            sim_rows = _assistant_rows(services, aid_sim)

            aid_run = services["agent_mgr"].create_agent(name="run-input").agent_id
            agent = services["agent_mgr"].get_agent(aid_run)
            response, _wait, visible, _only = _runner(services)._handle_commands_in_order(
                raw, agent, aid_run)
            run_observed = [r["data"] for r in visible if r.get("command") == "input"]
            run_rows = _assistant_rows(services, aid_run)

            assert response.strip() == ""
            assert len(sim_observed) == len(run_observed) == 1
            assert sim_observed[0]["status"] == run_observed[0]["status"] == "received"
            assert sim_observed[0]["input"] == run_observed[0]["input"] == item
            assert len(sim_rows) == len(run_rows) == 1
            assert set(sim_rows[0]) == set(run_rows[0])
            # The persisted row is the structured acknowledgement, never the raw
            # object alone (it carries status/hidden_tabs around the input).
            assert sim_rows[0].get("status") == "received"
            assert raw not in [r.content for r in
                               services["past_actions_svc"].get_recent_actions(aid_run, 50)
                               if r.role == "assistant"]
        finally:
            stop_services(services)


def test_diary_marker_block_is_not_mistaken_for_an_input_command() -> None:
    """The injected result JSON must not be re-scanned as a command-less input."""
    turn = '{"command":"write_diary","content":"x"}'
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            aid = services["agent_mgr"].create_agent(name="input-marker").agent_id
            agent = services["agent_mgr"].get_agent(aid)
            _runner(services)._handle_commands_in_order(turn, agent, aid)

            rows = [r for r in _assistant_rows(services, aid)
                    if r.get("status") == "received"]
            assert rows == []
        finally:
            stop_services(services)
