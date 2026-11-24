"""Smoke: set_alarm's clamped message reaches the assistant outcome identically.

agent.md (Testing rules) makes the simulator the contract: the same command
driven through ``_dispatch`` and through ``AgentRunner._handle_commands_in_order``
must leave the same observable state. The sibling clamp smoke pins the stored
alarm message and the *length* of the echoed outcome message; it does not pin the
exact structured ``__past_actions__`` payload. A path could echo a different
string of the same length (wrong cut end, escaped differently) and slip through.

This file observes the parsed outcome payload itself (with the random alarm_id
removed) plus the stored row — never banner wording or rendered result text.
Truthy non-string messages and JSON-special characters are the untested inputs.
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


def _drive(services: dict, agent_id: str, path: str, payload: dict) -> None:
    if path == "sim":
        dispatch(services, agent_id, payload)
    else:
        agent = services["agent_mgr"].get_agent(agent_id)
        _runner(services)._handle_commands_in_order(json.dumps(payload), agent, agent_id)


def _outcome_payloads(services: dict, agent_id: str) -> list[dict]:
    """Parsed assistant past-action payloads, with the random alarm_id removed."""
    payloads = []
    for row in services["past_actions_svc"].get_recent_actions(agent_id, 50):
        if row.role != "assistant":
            continue
        try:
            payload = json.loads(row.content)
        except (ValueError, TypeError):
            continue
        if isinstance(payload, dict) and "alarm_id" in payload:
            payload = dict(payload)
            payload.pop("alarm_id")
        payloads.append(payload)
    return payloads


def _stored_messages(services: dict, agent_id: str) -> list[str]:
    return [row["message"] for row in services["alarm_svc"].list_alarms(agent_id)]


def _observe(services: dict, agent_id: str):
    return _stored_messages(services, agent_id), _outcome_payloads(services, agent_id)


@pytest.mark.parametrize("message", [
    'a"b\\c\nd' + "x" * 600,        # JSON-special chars inside the clamped prefix
    "x" * 499 + '"\\' + "y" * 40,   # cut lands right on the special chars
])
def test_clamped_special_char_message_same_outcome_payload(message: str) -> None:
    """Both paths store and echo the identical clamped string in the outcome."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"special-{path}").agent_id
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": FUTURE, "message": message,
                })
                observed[path] = _observe(services, aid)
            assert observed["sim"] == observed["run"]
            assert observed["run"][0] == [message[:500]]
            assert observed["run"][1][-1]["message"] == message[:500]
        finally:
            stop_services(services)


@pytest.mark.parametrize("message", [12345, True, ["x", "y"], {"k": "v"}],
                         ids=["int", "bool", "list", "dict"])
def test_truthy_nonstring_message_same_outcome_payload(message) -> None:
    """Truthy non-string messages coerce to the same stored/outcome string."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"nonstr-{path}").agent_id
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": FUTURE, "message": message,
                })
                observed[path] = _observe(services, aid)
            assert observed["sim"] == observed["run"]
            assert observed["run"][0] == [str(message)[:500]]
        finally:
            stop_services(services)


def test_omitted_message_defaults_empty_on_both_paths() -> None:
    """Omitting message stores and echoes an empty string on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"nomsg-{path}").agent_id
                _drive(services, aid, path, {"command": "set_alarm", "time": FUTURE})
                observed[path] = _observe(services, aid)
            assert observed["sim"] == observed["run"]
            assert observed["run"] == ([""], [{"success": True, "time": FUTURE, "message": ""}])
        finally:
            stop_services(services)
