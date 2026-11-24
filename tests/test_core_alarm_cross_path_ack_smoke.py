"""Alarm progression: an alarm set on one dispatch path is acked on the other.

Sibling alarm smokes drive set -> progression -> acknowledge entirely within
one path (simulator or ``AgentRunner``). The human-simulation contract also
allows a human to set an alarm through the CLI and let the agent acknowledge it
on its next production turn (and vice versa). Both paths share ``AlarmService``,
so a cross-path pair must converge on the same pending/triggered state.

Observations are state only — alarm rows, pending/triggered ids and the
presence of an error key — never banner wording or log text.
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

FUTURE = "2099-01-01T00:00:00+00:00"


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
        endpoint_mgr=None,  # command handling never calls the LLM
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _drive(services: dict, aid: str, path: str, payload: dict) -> None:
    if path == "sim":
        dispatch(services, aid, payload)
    else:
        agent = services["agent_mgr"].get_agent(aid)
        _runner(services)._handle_commands_in_order(
            json.dumps(payload), agent, aid)


def _last_alarm_id(services: dict, aid: str) -> str:
    """Read the newly-set alarm id from the observable assistant outcome."""
    for row in reversed(services["past_actions_svc"].get_recent_actions(aid, 50)):
        if row.role != "assistant":
            continue
        try:
            payload = json.loads(row.content)
        except (ValueError, TypeError):
            continue
        if payload.get("alarm_id"):
            return payload["alarm_id"]
    raise AssertionError(f"no alarm id recorded for {aid}")


def _state(services: dict, aid: str) -> tuple[int, list[str], list[str]]:
    alarms = services["alarm_svc"]
    return (
        len(alarms.list_alarms(aid)),
        [a["id"] for a in alarms.get_pending_alarms(aid)],
        [a["id"] for a in alarms.get_triggered_alarms(aid)],
    )


@pytest.mark.parametrize("set_path,ack_path", [("sim", "run"), ("run", "sim")])
def test_cross_path_ack_clears_the_alarm(set_path: str, ack_path: str) -> None:
    """An alarm acknowledged on the other path disappears from every view."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            aid = services["agent_mgr"].create_agent(
                name=f"cross-ack-{set_path}-{ack_path}").agent_id

            _drive(services, aid, set_path, {
                "command": "set_alarm", "time": FUTURE, "message": "m",
            })
            before = _state(services, aid)
            assert before[0] == 1 and len(before[1]) == 1

            alarm_id = _last_alarm_id(services, aid)
            _drive(services, aid, ack_path, {
                "command": "acknowledge_alarm", "alarm_id": alarm_id,
            })

            after = _state(services, aid)
            assert after == (0, [], [])
        finally:
            stop_services(services)


@pytest.mark.parametrize("set_path,ack_path", [("sim", "run"), ("run", "sim")])
def test_cross_path_ack_of_unknown_id_records_an_error(set_path: str, ack_path: str) -> None:
    """A cross-path acknowledge of a foreign id leaves state and records error."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            aid = services["agent_mgr"].create_agent(
                name=f"cross-ack-err-{set_path}-{ack_path}").agent_id

            _drive(services, aid, set_path, {
                "command": "set_alarm", "time": FUTURE, "message": "m",
            })
            known_id = _last_alarm_id(services, aid)
            before = _state(services, aid)

            _drive(services, aid, ack_path, {
                "command": "acknowledge_alarm", "alarm_id": "no-such-id",
            })

            assert _state(services, aid) == before
            errors = []
            for row in services["past_actions_svc"].get_recent_actions(aid, 50):
                if row.role != "assistant":
                    continue
                try:
                    errors.append(json.loads(row.content))
                except (ValueError, TypeError):
                    continue
            assert any("error" in p for p in errors)
            assert known_id in before[1]
        finally:
            stop_services(services)
