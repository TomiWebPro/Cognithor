"""Parity smoke: omitted / non-string command inputs the sibling smokes miss.

agent.md makes the simulator the contract: a command driven through
``_dispatch`` and through ``AgentRunner._handle_commands_in_order`` must leave
the same observable state. Sibling parity files cover explicit values and
malformed *strings*; this file drives the adjacent shapes that never appear in
their parametrizations:

* note commands with the ``note_id`` key absent entirely,
* ``set_alarm`` / ``wait_until`` with ``time`` absent or empty,
* ``set_alarm`` with ``message`` absent (must match an explicit empty message),
* truthy non-string ``time`` (both paths must fail without partial state).

Only stored state is asserted — note bodies, alarm rows and parsed outcome
payloads — never the wording of a rendered message.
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


def _drive(services: dict, aid: str, path: str, payload: dict):
    if path == "sim":
        return dispatch(services, aid, payload)
    agent = services["agent_mgr"].get_agent(aid)
    return _runner(services)._handle_commands_in_order(json.dumps(payload), agent, aid)


def _outcomes(services: dict, aid: str) -> list[dict]:
    """Parsed assistant past-action payloads (user rows are path-specific noise)."""
    out = []
    for row in services["past_actions_svc"].get_recent_actions(aid, 50):
        if row.role != "assistant":
            continue
        try:
            out.append(json.loads(row.content))
        except (TypeError, ValueError):
            out.append(row.content)
    return out


def _note_state(services: dict, aid: str, note_id: str) -> tuple:
    row = services["notes_manager"].get_note(note_id, aid)
    if row is None:
        return None
    return (row["title"], row["content"], row["max_interactions"])


@pytest.mark.parametrize("payload", [
    {"command": "edit_note", "content": "changed"},
    {"command": "reset_note_lifetime", "max_interactions": 4},
    {"command": "delete_note"},
])
def test_absent_note_id_leaves_note_unchanged(payload: dict) -> None:
    """With no note_id key, neither path may mutate or delete the seeded note."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"absent-id-{path}").agent_id
                note_id = services["notes_manager"].create_note(aid, "seed", "orig", 3)
                before = _note_state(services, aid, note_id)
                _drive(services, aid, path, payload)  # note_id deliberately absent
                observed[path] = (before, _note_state(services, aid, note_id),
                                  _outcomes(services, aid))
            assert observed["sim"] == observed["run"]
            assert observed["run"][0] == observed["run"][1]
            assert observed["run"][2] == []  # no outcome recorded on either path
        finally:
            stop_services(services)


@pytest.mark.parametrize("payload", [
    {"command": "set_alarm"},
    {"command": "set_alarm", "time": ""},
    {"command": "wait_until"},
    {"command": "wait_until", "time": ""},
])
def test_missing_time_records_same_error_payload(payload: dict) -> None:
    """Absent and empty time are both rejected identically on the two paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"missing-{path}").agent_id
                _drive(services, aid, path, payload)
                observed[path] = (
                    [a["message"] for a in services["alarm_svc"].list_alarms(aid)],
                    _outcomes(services, aid),
                )
            assert observed["sim"] == observed["run"]
            outcomes = observed["run"][1]
            assert len(outcomes) == 1 and isinstance(outcomes[0], dict)
            assert "error" in outcomes[0]
        finally:
            stop_services(services)


def test_absent_message_matches_explicit_empty_message() -> None:
    """Omitting ``message`` stores the same empty alarm as passing ``""``."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"msg-{path}").agent_id
                _drive(services, aid, path, {"command": "set_alarm", "time": FUTURE})
                stored = [a["message"] for a in services["alarm_svc"].list_alarms(aid)]
                outcome = dict(_outcomes(services, aid)[-1])
                outcome.pop("alarm_id", None)  # generated id differs by agent
                observed[path] = (stored, outcome)
            assert observed["sim"] == observed["run"]
            assert observed["run"][0] == [""]
            assert observed["run"][1]["message"] == ""
        finally:
            stop_services(services)


@pytest.mark.parametrize("time_value", [12345, [FUTURE], {"iso": FUTURE}])
def test_truthy_nonstr_set_alarm_fails_without_partial_state(time_value) -> None:
    """A non-string alarm time raises on both paths and creates no alarm row.

    The runner str-coerces before ``fromisoformat`` while the simulator passes
    the raw value through, so the exception classes differ — but neither path
    leaves a partial alarm or past-action outcome behind. Only the effect is
    compared here; the class divergence is reported separately.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"nonstr-alarm-{path}").agent_id
                with pytest.raises(Exception):
                    _drive(services, aid, path, {"command": "set_alarm", "time": time_value})
                observed[path] = (
                    [a["message"] for a in services["alarm_svc"].list_alarms(aid)],
                    _outcomes(services, aid),
                )
            assert observed["sim"] == observed["run"]
            assert observed["run"] == ([], [])
        finally:
            stop_services(services)


@pytest.mark.parametrize("time_value", [12345, [FUTURE], {"iso": FUTURE}])
def test_truthy_nonstr_wait_until_records_same_error(time_value) -> None:
    """Both paths catch a non-string wait time and record the same error shape."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"nonstr-wait-{path}").agent_id
                _drive(services, aid, path, {"command": "wait_until", "time": time_value})
                outcomes = _outcomes(services, aid)
                assert len(outcomes) == 1 and isinstance(outcomes[0], dict)
                observed[path] = ("error" in outcomes[0],
                                  [a["message"] for a in services["alarm_svc"].list_alarms(aid)])
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)
