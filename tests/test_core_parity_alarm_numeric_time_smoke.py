"""Runner <-> simulator parity: a numeric alarm time takes the *success* branch.

``normalize_alarm_time`` (core/agent/command_input.py:220-231) str-coerces a
model-supplied time so both paths accept the same input set. Siblings only drive
values that FAIL coercion (``12345``, ``123.45``, containers, ``True``) and ISO
strings; the accepted compact-date form (``str(20990101) == "20990101"``, which
``datetime.fromisoformat`` parses as 2099-01-01) was never observed. This file
drives that form on both ``_dispatch`` and
``AgentRunner._handle_commands_in_order``, pairing it with the message clamp so
one command pins both the coercion and the persisted/clamped state.

Observations are state we set — stored alarm rows and assistant outcome *shapes*
(error vs success + clamped message length) — never rendered wording.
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

FUTURE_NUMERIC = 20990101          # str() -> "20990101" -> 2099-01-01
PAST_NUMERIC = 20010101            # str() -> "20010101" -> 2001-01-01 (rejected)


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
        _runner(services)._handle_commands_in_order(json.dumps(payload), agent, aid)


def _stored_alarms(services: dict, aid: str) -> list:
    """Stored (time, time_type, message) triples — the state the command owns."""
    return [(a["alarm_time"], a["time_type"], a["message"])
            for a in services["alarm_svc"].list_alarms(aid)]


def _assistant_shapes(services: dict, aid: str) -> list[str]:
    """Error, or success + clamped message length; never the message itself."""
    shapes = []
    for row in services["past_actions_svc"].get_recent_actions(aid, 50):
        if row.role != "assistant":
            continue
        try:
            payload = json.loads(row.content)
        except (TypeError, ValueError):
            shapes.append("other")
            continue
        if not isinstance(payload, dict):
            shapes.append("other")
        elif "error" in payload:
            shapes.append("error")
        elif payload.get("success") is True:
            shapes.append("success:" + str(len(payload.get("message", ""))))
        else:
            shapes.append("other")
    return shapes


@pytest.mark.parametrize("message", ["m" * 499, "m" * 501, "界" * 501])
def test_numeric_time_clamps_the_same_message_on_both_paths(message: str) -> None:
    """A coerced numeric time persists the same clamped alarm + outcome shape."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"numeric-time-{path}").agent_id
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": FUTURE_NUMERIC,
                    "message": message,
                })
                observed[path] = (_stored_alarms(services, aid),
                                  _assistant_shapes(services, aid))
            assert observed["sim"] == observed["run"]
            clamped = message[:500]
            assert observed["run"] == ([("20990101", "agent", clamped)],
                                       ["success:" + str(len(clamped))])
        finally:
            stop_services(services)


def test_numeric_past_time_is_rejected_identically_on_both_paths() -> None:
    """The same coercion on a past compact date stores nothing on either path."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"numeric-past-{path}").agent_id
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": PAST_NUMERIC,
                    "message": "x" * 600,
                })
                observed[path] = (_stored_alarms(services, aid),
                                  _assistant_shapes(services, aid))
            assert observed["sim"] == observed["run"] == ([], ["error"])
        finally:
            stop_services(services)
