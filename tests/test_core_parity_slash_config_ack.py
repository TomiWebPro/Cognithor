"""Leading-slash ``config`` / ``acknowledge_alarm`` parity with the runner.

The other parity files prove slash normalization for wait, note, diary, open,
execute and close. The two state-changing commands that were never driven with
a slash-prefixed name are ``config`` and ``acknowledge_alarm``; the shared
``normalize_command`` helper must let a human type ``///config`` into the
simulator and reach the same agent state as the production runner.

Per agent.md we compare only state we control (stored max_past_actions, which
alarm rows remain triggered), never the wording of a result.
"""

from __future__ import annotations

import datetime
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
        endpoint_mgr=None,
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _drive(services: dict, agent_id: str, path: str, command: dict) -> None:
    if path == "sim":
        dispatch(services, agent_id, command)
    else:
        agent = services["agent_mgr"].get_agent(agent_id)
        _runner(services)._handle_commands_in_order(json.dumps(command), agent, agent_id)


def _max_past_actions(services: dict, agent_id: str) -> int:
    return services["agent_mgr"].get_agent(agent_id).max_past_actions


def _triggered_ids(services: dict, agent_id: str) -> list[str]:
    return [a["id"] for a in services["alarm_svc"].get_triggered_alarms(agent_id)]


def test_leading_slash_config_sets_same_limit_both_paths() -> None:
    """A slash-prefixed config writes the same max_past_actions on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"slash-cfg-{path}").agent_id
                services["agent_mgr"].update_agent(
                    aid, agent_can_change_max_past_actions=True)
                _drive(services, aid, path, {
                    "command": "///config", "max_past_actions": 21,
                })
                observed[path] = _max_past_actions(services, aid)
            assert observed["sim"] == observed["run"] == 21
        finally:
            stop_services(services)


def test_leading_slash_config_denied_leaves_same_limit_both_paths() -> None:
    """When the agent may not change the limit, a slashed config changes nothing."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"slash-cfgdeny-{path}").agent_id
                default = _max_past_actions(services, aid)
                _drive(services, aid, path, {
                    "command": "//config", "max_past_actions": 42,
                })
                observed[path] = (_max_past_actions(services, aid) == default, default)
            assert observed["sim"] == observed["run"]
            assert observed["run"][0] is True
        finally:
            stop_services(services)


def test_leading_slash_acknowledge_alarm_clears_same_state_both_paths() -> None:
    """A slash-prefixed acknowledge clears the same fired alarm on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                services["alarm_scheduler"].stop()
                aid = services["agent_mgr"].create_agent(name=f"slash-ack-{path}").agent_id
                time_svc = services["time_svc"]
                now = time_svc.now()
                alarm_id = services["alarm_svc"].set_alarm(
                    aid, (now + datetime.timedelta(seconds=1)).isoformat(), message="m")
                time_svc.set_config(
                    agent_epoch=(now + datetime.timedelta(seconds=2)).isoformat())
                assert [a["id"] for a in services["alarm_svc"].check_alarms(aid)] == [alarm_id]
                assert _triggered_ids(services, aid) == [alarm_id]
                _drive(services, aid, path, {
                    "command": "///acknowledge_alarm", "alarm_id": alarm_id,
                })
                observed[path] = _triggered_ids(services, aid)
            assert observed["sim"] == observed["run"] == []
        finally:
            stop_services(services)
