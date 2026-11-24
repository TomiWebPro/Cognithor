"""Smoke: set_alarm message clamp + missing-time past-action recording parity.

agent.md (Testing rules) makes the simulator the contract: the same command
driven through ``_dispatch`` and through ``AgentRunner._handle_commands_in_order``
must leave the same observable state. This file pins the two alarm-input edges
that are easiest to let drift: the optional ``message`` (clamp + coercion) and
the "no usable time" branches (the structured outcome recorded in
``__past_actions__``).

Observations are state we set — stored alarm rows, message lengths and parsed
outcome payloads — never the wording of a rendered message. A still-open drift
(#155) keeps its assertion under xfail so a fix flips it to XPASS.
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
PAST = "2001-01-01T00:00:00+00:00"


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


def _drive(services: dict, aid: str, path: str, payload: dict) -> None:
    if path == "sim":
        dispatch(services, aid, payload)
    else:
        agent = services["agent_mgr"].get_agent(aid)
        _runner(services)._handle_commands_in_order(json.dumps(payload), agent, aid)


def _alarm_messages(services: dict, aid: str) -> list[str]:
    return [a["message"] for a in services["alarm_svc"].list_alarms(aid)]


def _outcome_message_lengths(services: dict, aid: str) -> list[int]:
    """Lengths of the clamped message echoed in structured assistant outcomes."""
    lengths = []
    for row in services["past_actions_svc"].get_recent_actions(aid, 50):
        if row.role != "assistant":
            continue
        try:
            payload = json.loads(row.content)
        except (ValueError, TypeError):
            continue
        message = payload.get("message") if isinstance(payload, dict) else None
        if isinstance(message, str):
            lengths.append(len(message))
    return lengths


def _assistant_outcomes(services: dict, aid: str) -> list[dict]:
    """Parsed assistant past-action payloads (user rows are path-specific noise)."""
    outcomes = []
    for row in services["past_actions_svc"].get_recent_actions(aid, 50):
        if row.role != "assistant":
            continue
        try:
            outcomes.append(json.loads(row.content))
        except (ValueError, TypeError):
            outcomes.append(row.content)
    return outcomes


@pytest.mark.parametrize("raw_len, stored_len", [(499, 499), (500, 500), (501, 500)])
def test_alarm_message_clamp_same_stored_state(raw_len: int, stored_len: int) -> None:
    """Both paths clamp a long message to the same stored/outcome length."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"clamp-{path}").agent_id
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": FUTURE, "message": "x" * raw_len,
                })
                observed[path] = (
                    [len(m) for m in _alarm_messages(services, aid)],
                    _outcome_message_lengths(services, aid),
                )
            assert observed["sim"] == observed["run"]
            assert observed["run"] == ([stored_len], [stored_len])
        finally:
            stop_services(services)


@pytest.mark.parametrize("message", [
    "x" * 501,                 # boundary: truncate from the front only
    "界" * 501,                # multibyte: clamp counts code points, not bytes
    "a" * 499 + "界界界",       # mixed: cut lands between ASCII and CJK
])
def test_alarm_message_clamp_exact_content_same(message: str) -> None:
    """Both paths store and echo the *same* clamped string, not just its length.

    Length-only checks cannot catch a path that clamps from the wrong end or
    mistakes UTF-8 bytes for characters. Compare the exact values here.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"clamp-exact-{path}").agent_id
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": FUTURE, "message": message,
                })
                observed[path] = (
                    _alarm_messages(services, aid),
                    _outcome_message_lengths(services, aid),
                )
            assert observed["sim"] == observed["run"]
            assert observed["run"][0] == [message[:500]]
            assert observed["run"][1] == [len(message[:500])]
        finally:
            stop_services(services)


@pytest.mark.parametrize("message", [0, False, [], {"note": "x"}])
def test_nonstr_message_same_stored_value(message) -> None:
    """Falsy / non-string messages coerce to the same stored string on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"coerce-{path}").agent_id
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": FUTURE, "message": message,
                })
                stored = _alarm_messages(services, aid)
                assert len(stored) == 1 and isinstance(stored[0], str)
                observed[path] = stored
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)


def test_wait_until_missing_time_same_assistant_outcome() -> None:
    """A missing wait_until time records the same structured error on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"wmissing-{path}").agent_id
                _drive(services, aid, path, {"command": "wait_until"})
                observed[path] = _assistant_outcomes(services, aid)
            assert observed["sim"] == observed["run"]
            assert observed["run"] and "error" in observed["run"][-1]
        finally:
            stop_services(services)


@pytest.mark.parametrize("payload", [
    {"command": "set_alarm", "time": PAST, "message": "m"},
    {"command": "wait_until", "time": PAST},
])
def test_past_time_same_assistant_outcome(payload: dict) -> None:
    """A past alarm/wait time records the same structured error on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"past-{path}").agent_id
                _drive(services, aid, path, payload)
                observed[path] = _assistant_outcomes(services, aid)
            assert observed["sim"] == observed["run"]
            assert observed["run"] and "error" in observed["run"][-1]
        finally:
            stop_services(services)


@pytest.mark.xfail(reason="known drift #155: simulator omits the assistant past action for set_alarm with missing time", strict=False)
def test_set_alarm_missing_time_same_assistant_outcome() -> None:
    """Missing set_alarm time should record the same outcome on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"amissing-{path}").agent_id
                _drive(services, aid, path, {"command": "set_alarm"})
                observed[path] = _assistant_outcomes(services, aid)
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)
