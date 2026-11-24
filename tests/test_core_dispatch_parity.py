"""Simulator <-> production parity for the remaining core commands.

agent.md makes the simulator the contract: ``_dispatch`` must accept exactly
what ``AgentRunner._handle_commands_in_order`` accepts, and both must leave the
same observable state. ``test_core_parity.py`` covers the already-filed drifts
(message clamp, missing-time past action, leading slash, note/diary coercion);
this file closes the gap for the commands that path does not exercise — config,
acknowledge_alarm, list_diary and multi-command ordering.

Per the testing rules we compare *state* (tab/agent/alarm/note rows, presence of
an error outcome), never the wording of a message.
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
    """Detach accumulated root DbLogHandlers for the duration of each test.

    make_services() adds a DbLogHandler to the root logger on every call; across
    a full-suite run these accumulate and point at deleted temp log DBs, so a
    warning emitted on the runner path recurses through the stale handlers.
    Keep this file's tests isolated from that harness artifact, then restore.
    """
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def _runner(services: dict) -> AgentRunner:
    """Build a production runner over the same service stack the sim uses."""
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


def _fresh_agent(services: dict, name: str) -> str:
    return services["agent_mgr"].create_agent(name=name).agent_id


def _sim(services: dict, agent_id: str, command):
    return dispatch(services, agent_id, command)


def _run(services: dict, agent_id: str, command: str):
    agent = services["agent_mgr"].get_agent(agent_id)
    return _runner(services)._handle_commands_in_order(command, agent, agent_id)


def _assistant_payloads(services: dict, agent_id: str) -> list[dict]:
    """Structured assistant past actions, decoded (observable, not wording)."""
    rows = services["past_actions_svc"].get_recent_actions(agent_id, 50)
    payloads = []
    for r in rows:
        if r.role != "assistant":
            continue
        try:
            payloads.append(json.loads(r.content))
        except (ValueError, TypeError):
            pass
    return payloads


def _error_recorded(services: dict, agent_id: str) -> bool:
    return any("error" in p for p in _assistant_payloads(services, agent_id))


def _diary_contents(services: dict, agent_id: str) -> list[str]:
    return [e.content for e in services["diary_svc"].list_entries(agent_id)]


def test_config_invalid_value_same_state() -> None:
    """A rejected config must not change agent state on either path."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path, drive in (("sim", _sim), ("run", _run)):
                aid = _fresh_agent(services, f"cfg-invalid-{path}")
                default = services["agent_mgr"].get_agent(aid).max_past_actions
                payload = {"command": "config", "max_past_actions": "not-an-int"}
                drive(services, aid, payload if path == "sim" else json.dumps(payload))
                observed[path] = (
                    services["agent_mgr"].get_agent(aid).max_past_actions == default,
                    _error_recorded(services, aid),
                )
            assert observed["sim"] == observed["run"] == (True, True)
        finally:
            stop_services(services)


def test_config_valid_value_same_state() -> None:
    """An accepted config must set the same limit on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path, drive in (("sim", _sim), ("run", _run)):
                aid = _fresh_agent(services, f"cfg-valid-{path}")
                services["agent_mgr"].update_agent(
                    aid, agent_can_change_max_past_actions=True)
                payload = {"command": "config", "max_past_actions": 7}
                drive(services, aid, payload if path == "sim" else json.dumps(payload))
                observed[path] = services["agent_mgr"].get_agent(aid).max_past_actions
            assert observed["sim"] == observed["run"] == 7
        finally:
            stop_services(services)


def test_acknowledge_alarm_same_state() -> None:
    """Acknowledging a fired alarm clears it identically on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path, drive in (("sim", _sim), ("run", _run)):
                aid = _fresh_agent(services, f"ack-{path}")
                alarm_id = services["alarm_svc"].set_alarm(aid, FUTURE, message="m")
                services["alarm_svc"].check_alarms(aid)  # pending -> fired
                payload = {"command": "acknowledge_alarm", "alarm_id": alarm_id}
                drive(services, aid, payload if path == "sim" else json.dumps(payload))
                observed[path] = [
                    a["id"] for a in services["alarm_svc"].get_triggered_alarms(aid)
                ]
            assert observed["sim"] == observed["run"] == []
        finally:
            stop_services(services)


def test_acknowledge_unknown_alarm_clean_error_both_paths() -> None:
    """An unknown alarm id is a clean, observable error on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path, drive in (("sim", _sim), ("run", _run)):
                aid = _fresh_agent(services, f"ack-unk-{path}")
                payload = {"command": "acknowledge_alarm", "alarm_id": "no-such-alarm"}
                drive(services, aid, payload if path == "sim" else json.dumps(payload))
                observed[path] = _error_recorded(services, aid)
            assert observed["sim"] == observed["run"] is True
        finally:
            stop_services(services)


def test_list_diary_after_write_same_state() -> None:
    """A diary write then list yields the same entries through both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path, drive in (("sim", _sim), ("run", _run)):
                aid = _fresh_agent(services, f"diary-{path}")
                write = {"command": "write_diary", "content": "entry"}
                drive(services, aid, write if path == "sim" else json.dumps(write))
                listing = {"command": "list_diary"}
                drive(services, aid, listing if path == "sim" else json.dumps(listing))
                observed[path] = _diary_contents(services, aid)
            assert observed["sim"] == observed["run"] == ["entry"]
        finally:
            stop_services(services)


def test_multiple_commands_in_one_interaction_same_state() -> None:
    """A batched create_note + write_diary leaves the same state on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"batch-{path}")
                if path == "sim":
                    dispatch(services, aid, [
                        {"command": "create_note", "title": "A", "content": "x"},
                        {"command": "write_diary", "content": "d"},
                    ])
                else:
                    _run(services, aid,
                         '{"command":"create_note","title":"A","content":"x"}'
                         '{"command":"write_diary","content":"d"}')
                observed[path] = (
                    len(services["notes_manager"].list_notes(aid)),
                    len(services["diary_svc"].list_entries(aid)),
                )
            assert observed["sim"] == observed["run"] == (1, 1)
        finally:
            stop_services(services)
