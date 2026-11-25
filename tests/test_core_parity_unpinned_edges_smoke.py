"""Unpinned parity edges across the four guarded command behaviours.

agent.md (Testing rules) makes ``sim_agent_service._dispatch`` the contract: a
payload driven through it and through ``AgentRunner._handle_commands_in_order``
must leave the same observable state. Sibling files pin the clamp boundary,
slash names, missing-time errors and note/diary coercion for the common forms;
this one closes combinations they never drive through both paths:

* uppercase canonical command names (no leading slash),
* ``wait_until`` with an explicit null ``time``,
* a long container alarm message echoed inside the structured outcome,
* boolean bounds on ``reset_note_lifetime``,
* a missing alarm time reached through a shortcut-key object.

Only stored rows and structured past-action payloads are observed — never
result wording, ids or timestamps.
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


def _drive(services: dict, agent_id: str, path: str, payload) -> None:
    raw = payload if isinstance(payload, str) else json.dumps(payload)
    if path == "sim":
        dispatch(services, agent_id, raw)
    else:
        agent = services["agent_mgr"].get_agent(agent_id)
        _runner(services)._handle_commands_in_order(raw, agent, agent_id)


def _both(services: dict, name: str, payload) -> dict:
    """Drive one payload on both paths against clean agents."""
    seen = {}
    for path in ("sim", "run"):
        aid = services["agent_mgr"].create_agent(name=f"{name}-{path}").agent_id
        _drive(services, aid, path, payload)
        seen[path] = aid
    return seen


def _assistant_payloads(services: dict, agent_id: str) -> list[dict]:
    """Structured assistant past actions (never free-form response text)."""
    out = []
    for row in services["past_actions_svc"].get_recent_actions(agent_id, 50):
        if row.role != "assistant":
            continue
        try:
            payload = json.loads(row.content)
        except (ValueError, TypeError):
            continue
        if isinstance(payload, dict):
            out.append(payload)
    return out


def _error_key_sets(services: dict, agent_id: str) -> list[set]:
    return [set(p) for p in _assistant_payloads(services, agent_id) if "error" in p]


def test_uppercase_canonical_commands_land_in_same_state() -> None:
    """Uppercase names are lowercased on both paths (only slash names are inert)."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            alarm_agents = _both(services, "upper-alarm", {
                "command": "SET_ALARM", "time": FUTURE, "message": "m",
            })
            alarms = {
                path: [(a["message"], a["time_type"])
                       for a in services["alarm_svc"].list_alarms(aid)]
                for path, aid in alarm_agents.items()
            }
            assert alarms["sim"] == alarms["run"] == [("m", "agent")]

            note_agents = _both(services, "upper-note", {
                "command": "CREATE_NOTE", "title": "T", "content": "c",
            })
            notes = {
                path: [(n["title"], n["content"])
                       for n in services["notes_manager"].list_notes(aid)]
                for path, aid in note_agents.items()
            }
            assert notes["sim"] == notes["run"] == [("T", "c")]
        finally:
            stop_services(services)


def test_wait_until_explicit_none_time_records_same_error_past_action() -> None:
    """An explicit null time takes the same falsy guard on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            seen = _both(services, "until-none", {
                "command": "wait_until", "time": None,
            })
            errors = {
                path: _error_key_sets(services, aid) for path, aid in seen.items()
            }
            assert errors["sim"] == errors["run"] == [{"error"}]
        finally:
            stop_services(services)


def test_long_container_alarm_message_outcome_clamps_identically() -> None:
    """Coerce-then-clamp is echoed into the same structured outcome on both paths."""
    message = ["m" * 100] * 8
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            seen = _both(services, "container-echo", {
                "command": "set_alarm", "time": FUTURE, "message": message,
            })
            observed = {}
            for path, aid in seen.items():
                outcomes = [p for p in _assistant_payloads(services, aid)
                            if p.get("success") is True and "message" in p]
                assert len(outcomes) == 1, path
                observed[path] = outcomes[0]["message"]
            assert observed["sim"] == observed["run"] == str(message)[:500]
            assert len(observed["run"]) == 500
        finally:
            stop_services(services)


@pytest.mark.parametrize("bound, expected", [(True, 1), (False, 0)])
def test_reset_note_lifetime_bool_bound_same_stored_value(bound, expected) -> None:
    """Bool bounds int-coerce to the same stored note lifetime on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"reset-bool-{path}").agent_id
                note_id = services["notes_manager"].create_note(aid, "T", "orig", 5)
                _drive(services, aid, path, {
                    "command": "reset_note_lifetime", "note_id": note_id,
                    "max_interactions": bound,
                })
                observed[path] = services["notes_manager"].get_note(note_id, aid)[
                    "max_interactions"
                ]
            assert observed["sim"] == observed["run"] == expected
        finally:
            stop_services(services)


def test_shortcut_key_missing_time_same_error_past_action() -> None:
    """A shortcut-key object normalizes to a missing-time command on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            seen = _both(services, "shortcut-no-time", {
                "set_alarm": {"message": "m"},
            })
            errors = {
                path: _error_key_sets(services, aid) for path, aid in seen.items()
            }
            assert errors["sim"] == errors["run"] == [{"error"}]
        finally:
            stop_services(services)
