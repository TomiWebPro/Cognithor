"""Runner/simulator parity gaps: one command, one stored world.

agent.md (Testing rules) makes ``sim_agent_service._dispatch`` the contract:
a brace command driven through it and through
``AgentRunner._handle_commands_in_order`` must leave the same observable state
for a human rehearsing the turn. Siblings pin the individual families; this
file holds the residual seams together in one smoke: clamped set_alarm
messages, missing-time error recording, slash-prefixed (inert) command names,
and note/diary parameter coercion.

Observations are stored state only — alarm/note/diary rows and the shape of
assistant past actions (payload keys) — never error wording or rendered text.
The known slash-trace drift is left as a non-strict xfail so a symmetric fix
flips it to XPASS instead of silently rotting.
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
    raw = json.dumps(payload)
    if path == "sim":
        dispatch(services, aid, raw)
    else:
        agent = services["agent_mgr"].get_agent(aid)
        _runner(services)._handle_commands_in_order(raw, agent, aid)


def _assistant_payloads_with(services: dict, aid: str, key: str) -> list[tuple]:
    """Parsed assistant past-action dicts carrying ``key`` (structure only)."""
    found = []
    for row in services["past_actions_svc"].get_recent_actions(aid, 50):
        if row.role != "assistant":
            continue
        try:
            value = json.loads(row.content)
        except (ValueError, TypeError):
            continue
        if isinstance(value, dict) and key in value:
            found.append(tuple(sorted(value.keys())))
    return found


def _domain_state(services: dict, aid: str) -> tuple:
    """Alarms, notes and diary entries owned by ``aid``."""
    return (
        len(services["alarm_svc"].list_alarms(aid)),
        len(services["notes_manager"].list_notes(aid)),
        len(services["diary_svc"].list_diary_command_payload(aid)["entries"]),
    )


@pytest.mark.parametrize("length", [500, 700])
def test_clamped_alarm_message_same_stored_state(length: int) -> None:
    """Both paths persist the same bounded alarm message and one outcome."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            future = (services["time_svc"].now()
                      + datetime.timedelta(hours=1)).isoformat()
            message = "M" * length
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"clamp-{length}-{path}").agent_id
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": future, "message": message,
                })
                alarms = services["alarm_svc"].list_alarms(aid)
                assert len(alarms) == 1
                observed[path] = (
                    len(alarms[0]["message"]),
                    alarms[0]["message"] == message[:500],
                    _assistant_payloads_with(services, aid, "success"),
                )
            assert observed["sim"] == observed["run"] == (500, True, [("alarm_id", "message", "success", "time")])
        finally:
            stop_services(services)


@pytest.mark.parametrize("command", ["set_alarm", "wait_until"])
def test_missing_time_records_one_error_on_both_paths(command: str) -> None:
    """An omitted required time is one assistant error and no domain change."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"missing-{command}-{path}").agent_id
                _drive(services, aid, path, {"command": command})
                observed[path] = (
                    _domain_state(services, aid),
                    _assistant_payloads_with(services, aid, "error"),
                )
            assert observed["sim"] == observed["run"] == ((0, 0, 0), [("error",)])
        finally:
            stop_services(services)


@pytest.mark.parametrize("command", ["/set_alarm", "/create_note", "/write_diary"])
def test_leading_slash_commands_leave_same_domain_state(command: str) -> None:
    """A slash-prefixed name must not mutate alarms, notes or diary."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            future = (services["time_svc"].now()
                      + datetime.timedelta(hours=1)).isoformat()
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"slash-{command}-{path}").agent_id
                _drive(services, aid, path, {
                    "command": command, "time": future, "message": "x",
                    "title": "t", "content": "c",
                })
                observed[path] = _domain_state(services, aid)
            assert observed["sim"] == observed["run"] == (0, 0, 0)
        finally:
            stop_services(services)


@pytest.mark.xfail(
    strict=False,
    reason=("known drift #110: simulator records an extra assistant "
            "'Unknown command' past action for slash-prefixed names while "
            "AgentRunner consumes the block silently"),
)
@pytest.mark.parametrize("command", ["/set_alarm", "/create_note"])
def test_leading_slash_same_assistant_trace(command: str) -> None:
    """A human should see the same past-action trace on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"slash-trace-{command}-{path}").agent_id
                _drive(services, aid, path, {"command": command})
                observed[path] = len(_assistant_payloads_with(services, aid, "error"))
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)


def test_note_diary_param_coercion_same_stored_state() -> None:
    """Numeric/bool params coerce to the same note rows and diary entries."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"coerce-{path}").agent_id
                _drive(services, aid, path, {
                    "command": "create_note", "title": 123.5,
                    "content": True, "max_interactions": 7.9,
                })
                _drive(services, aid, path, {
                    "command": "write_diary", "content": 123.5,
                })
                notes = services["notes_manager"].list_notes(aid)
                diary = services["diary_svc"].list_diary_command_payload(aid)
                observed[path] = (
                    [(n["title"], n["content"], n["max_interactions"])
                     for n in notes],
                    [e["content"] for e in diary["entries"]],
                )
            assert observed["sim"] == observed["run"] == (
                [("123.5", "True", 7)], ["123.5"],
            )
        finally:
            stop_services(services)
