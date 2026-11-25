"""Smoke: missing-time commands record the same structured outcome on both paths.

agent.md makes the simulator the contract: a command driven through
``_dispatch`` and through ``AgentRunner._handle_commands_in_order`` must leave
the same observable state. This file pins the four commands whose *required*
argument can be omitted — the branch that is easiest to turn into a silent
no-op on one path while the other records a bounded error.

An older xfail (#155) claimed the simulator dropped the missing-``set_alarm``
past action; both paths now record it, so these are unmarked guards.
Observations are the structured outcomes we set (parsed past-action payloads),
never the wording of a rendered interface.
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

MISSING_TIME_COMMANDS = ["set_alarm", "wait_until", "acknowledge_alarm", "config"]


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (harness artifact, see siblings)."""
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
        endpoint_mgr=None,  # _handle_commands_in_order never calls the LLM
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _drive(services: dict, aid: str, path: str, payload) -> None:
    if path == "sim":
        dispatch(services, aid, payload)
    else:
        agent = services["agent_mgr"].get_agent(aid)
        _runner(services)._handle_commands_in_order(json.dumps(payload), agent, aid)


def _assistant_outcomes(services: dict, aid: str) -> list[dict]:
    """Parsed assistant past actions — the user rows are path-specific noise."""
    outcomes = []
    for row in services["past_actions_svc"].get_recent_actions(aid, 50):
        if row.role != "assistant":
            continue
        try:
            outcomes.append(json.loads(row.content))
        except (ValueError, TypeError):
            outcomes.append(row.content)
    return outcomes


def _domain_state(services: dict, aid: str) -> tuple:
    """State these commands would have created had they not been rejected."""
    return (
        len(services["alarm_svc"].list_alarms(aid)),
        len(services["notes_manager"].list_notes(aid)),
        len(services["diary_svc"].list_entries(aid)),
        len([t for t in services["app_tab_mgr"].list_open_apps(aid)
             if not t.is_persistent]),
    )


@pytest.mark.parametrize("command", MISSING_TIME_COMMANDS)
def test_missing_required_argument_same_outcome(command: str) -> None:
    """Both paths record one bounded error and create no domain state."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"missing-{command}-{path}").agent_id
                _drive(services, aid, path, {"command": command})
                outcomes = _assistant_outcomes(services, aid)
                assert len(outcomes) == 1 and isinstance(outcomes[0], dict)
                assert set(outcomes[0]) == {"error"}
                observed[path] = (outcomes, _domain_state(services, aid))
            assert observed["sim"] == observed["run"]
            assert observed["run"][1] == (0, 0, 0, 0)
        finally:
            stop_services(services)


def test_missing_arguments_in_one_batch_same_outcome_sequence() -> None:
    """A single turn mixing all four rejected commands leaves identical state."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            batch = [{"command": command} for command in MISSING_TIME_COMMANDS]
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"missing-batch-{path}").agent_id
                _drive(services, aid, path, batch)
                observed[path] = (_assistant_outcomes(services, aid),
                                  _domain_state(services, aid))
            assert observed["sim"] == observed["run"]
            assert len(observed["run"][0]) == len(MISSING_TIME_COMMANDS)
            assert observed["run"][1] == (0, 0, 0, 0)
        finally:
            stop_services(services)
