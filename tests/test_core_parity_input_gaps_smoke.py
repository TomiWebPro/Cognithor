"""Smoke: remaining runner/simulator input-parity gaps.

agent.md makes the simulator the contract: the same command driven through
``_dispatch`` and through ``AgentRunner._handle_commands_in_order`` must leave
the same observable state. Sibling files cover the boundary lengths, the plain
missing-time cases, canonical slash names and the common note/diary coercions.
This file pins the edges they leave open:

* falsy ``set_alarm`` messages (exact stored string, not just a length),
* *malformed* (list/dict/zero) alarm times, which must record one error outcome
  on each path rather than crash or silently swallow the block,
* slash-prefixed names that are also mixed-case or multiply-prefixed (still
  inert on both paths — no simulator-only affordance), and
* explicit ``None`` edit content and bool/float note params.

Observations are stored rows and parsed outcome shapes — never rendered wording.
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


def _outcomes(services: dict, aid: str) -> list[dict]:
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


def _agent(services: dict, name: str) -> str:
    return services["agent_mgr"].create_agent(name=name).agent_id


@pytest.mark.parametrize("message", [0, False, [], {}])
def test_falsy_alarm_message_stores_exact_empty_string(message) -> None:
    """Falsy messages coerce to the exact same stored/echoed string on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _agent(services, f"falsy-{path}")
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": FUTURE, "message": message,
                })
                stored = [a["message"] for a in services["alarm_svc"].list_alarms(aid)]
                echoed = [o.get("message") for o in _outcomes(services, aid)
                          if isinstance(o, dict) and "message" in o]
                observed[path] = (stored, echoed)
            assert observed["sim"] == observed["run"]
            assert observed["run"] == ([""], [""])
        finally:
            stop_services(services)


@pytest.mark.parametrize("time", [[], {}, 0, False])
def test_malformed_alarm_time_records_one_error_both_paths(time) -> None:
    """A non-string falsy time is rejected + recorded, identically, on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _agent(services, f"badtime-{path}")
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": time, "message": "no time",
                })
                observed[path] = (
                    services["alarm_svc"].list_alarms(aid),
                    _outcomes(services, aid),
                )
            assert observed["sim"] == observed["run"]
            assert observed["run"][0] == []
            assert len(observed["run"][1]) == 1
            assert "error" in observed["run"][1][0]
        finally:
            stop_services(services)


@pytest.mark.parametrize("command", [
    "/SET_ALARM", "//config", "///wait", "/WAIT_UNTIL",
])
def test_slashed_mixed_case_command_leaves_same_domain_state(command: str) -> None:
    """Slash-prefixed (also upper/multi-prefixed) names stay inert on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            payload = {
                "command": command,
                "time": FUTURE,
                "duration": 5,
                "max_past_actions": 12,
                "title": "untouched",
            }
            observed = {}
            for path in ("sim", "run"):
                aid = _agent(services, f"slash-{path}")
                _drive(services, aid, path, payload)
                observed[path] = (
                    services["alarm_svc"].list_alarms(aid),
                    services["notes_manager"].list_notes(aid),
                    services["agent_mgr"].get_agent(aid).max_past_actions,
                )
            assert observed["sim"] == observed["run"]
            assert observed["run"][0] == []
            assert observed["run"][1] == []
        finally:
            stop_services(services)


def test_edit_note_explicit_none_content_is_noop_both_paths() -> None:
    """Explicit ``content: None`` leaves title and body untouched on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _agent(services, f"nonecontent-{path}")
                note_id = services["notes_manager"].create_note(
                    aid, title="ORIGINAL", content="BODY",
                )
                _drive(services, aid, path, {
                    "command": "edit_note", "note_id": note_id,
                    "content": None, "title": "NEW",
                })
                note = services["notes_manager"].get_note(note_id, aid)
                observed[path] = (note["title"], note["content"])
            assert observed["sim"] == observed["run"]
            assert observed["run"] == ("ORIGINAL", "BODY")
        finally:
            stop_services(services)


def test_bool_and_float_note_params_same_state() -> None:
    """Bool/float note params coerce to the same stored note on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _agent(services, f"notecoerce-{path}")
                _drive(services, aid, path, {
                    "command": "create_note",
                    "title": True, "content": 1.5, "max_interactions": False,
                })
                notes = services["notes_manager"].list_notes(aid)
                assert len(notes) == 1
                note = notes[0]
                observed[path] = (
                    note["title"], note["content"], note["max_interactions"],
                )
            assert observed["sim"] == observed["run"]
            # False -> 0 -> clamped to 1 by parse_note_lifetime (never born dead).
            assert observed["run"] == ("True", "1.5", 1)
        finally:
            stop_services(services)
