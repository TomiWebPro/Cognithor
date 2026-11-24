"""Simulator <-> runner parity for ``wait_until`` with no ``time`` at all.

agent.md rule 3 makes the simulator the contract: the same command driven
through ``_dispatch`` and through ``AgentRunner._handle_commands_in_order``
must leave the same observable state. The sibling time-command file covers the
empty-string ``time`` branch (a known drift, xfail #165) and the past-time /
``time_type`` branches. This file closes the remaining missing-time case: the
``time`` key omitted entirely, which the two paths agree on.

Only state we set is compared — the assistant past-action payload and the
absence of alarm / wait side effects — never message wording.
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


def _drive(services: dict, agent_id: str, path: str, payload: dict):
    if path == "sim":
        return dispatch(services, agent_id, payload)
    agent = services["agent_mgr"].get_agent(agent_id)
    return _runner(services)._handle_commands_in_order(json.dumps(payload), agent, agent_id)


def _assistant_outcomes(services: dict, agent_id: str) -> list[dict]:
    rows = services["past_actions_svc"].get_recent_actions(agent_id, 50)
    parsed = []
    for r in rows:
        if r.role != "assistant":
            continue
        try:
            parsed.append(json.loads(r.content))
        except (ValueError, TypeError):
            parsed.append({"raw": r.content})
    return parsed


def _observed(services: dict, agent_id: str) -> tuple:
    """Domain state both paths must agree on for this command."""
    return (
        _assistant_outcomes(services, agent_id),
        len(services["alarm_svc"].list_alarms(agent_id)),
    )


@pytest.mark.parametrize("command", ["wait_until", "/wait_until", "///wait_until"])
def test_omitted_time_records_same_missing_time_error_on_both_paths(command: str) -> None:
    """No ``time`` key: both paths record the same clean error, no wait/alarm.

    Includes the leading-slash forms so the shared command normalization is
    pinned for this branch too (the slash is not a separate command).
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"wait-missing-{path}").agent_id
                _drive(services, aid, path, {"command": command})
                observed[path] = _observed(services, aid)

            assert observed["sim"] == observed["run"]
            # One structured assistant error row; no alarm created on either path.
            # Assert the payload shape only — never the wording of the error.
            assert len(observed["run"][0]) == 1
            assert isinstance(observed["run"][0][0], dict)
            assert "error" in observed["run"][0][0]
            assert observed["run"][1] == 0
        finally:
            stop_services(services)
