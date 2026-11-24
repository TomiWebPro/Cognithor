"""Smoke: the four owned parity cases through shortcut-key objects.

agent.md (Testing rules) makes the simulator the contract. Sibling smokes drive
the owned cases with an explicit ``{"command": ...}`` field; this file drives
the human-friendly shortcut form (``{"set_alarm": {...}}``,
``{"create_note": {...}}``, ...) which ``core.agent.command_input.normalize_item``
rewrites on *both* paths. It pins the three cases not yet exercised in that form:
set_alarm message clamp, missing-time past-action recording, and note/diary
param coercion (leading-slash names in batch/embedded forms live in a sibling).

Observations are stored state — clamped message lengths, the count of assistant
error outcomes, note/diary rows — never the wording of a result or interface.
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


def _drive(services: dict, aid: str, path: str, payload) -> None:
    if path == "sim":
        dispatch(services, aid, payload)
    else:
        agent = services["agent_mgr"].get_agent(aid)
        raw = payload if isinstance(payload, str) else json.dumps(payload)
        _runner(services)._handle_commands_in_order(raw, agent, aid)


def _alarm_messages(services: dict, aid: str) -> list[str]:
    return [a["message"] for a in services["alarm_svc"].list_alarms(aid)]


def _error_outcome_count(services: dict, aid: str) -> int:
    """Count assistant past actions whose parsed payload carries an error key."""
    count = 0
    for row in services["past_actions_svc"].get_recent_actions(aid, 50):
        if row.role != "assistant":
            continue
        try:
            payload = json.loads(row.content)
        except (ValueError, TypeError):
            continue
        if isinstance(payload, dict) and "error" in payload:
            count += 1
    return count


def _note_states(services: dict, aid: str) -> list[tuple]:
    return [
        (n["title"], n["content"])
        for n in services["notes_manager"].list_notes(aid)
    ]


def _diary_contents(services: dict, aid: str) -> list[str]:
    return [e.content for e in services["diary_svc"].list_entries(aid)]


@pytest.mark.parametrize("raw_len", [499, 500, 700])
def test_shortcut_set_alarm_clamps_message_on_both_paths(raw_len: int) -> None:
    """A long shortcut-object message is clamped to the same stored length."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"shortcut-clamp-{path}").agent_id
                _drive(services, aid, path, {
                    "set_alarm": {"time": FUTURE, "message": "x" * raw_len},
                })
                observed[path] = [len(m) for m in _alarm_messages(services, aid)]
            assert observed["sim"] == observed["run"] == [min(raw_len, 500)]
        finally:
            stop_services(services)


@pytest.mark.parametrize("value", [
    {"message": "no time field"},
    {"time": "", "message": "empty time"},
])
def test_shortcut_set_alarm_missing_time_records_one_error(value: dict) -> None:
    """A time-less shortcut set_alarm leaves one assistant error outcome per path."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"shortcut-missing-{path}").agent_id
                _drive(services, aid, path, {"set_alarm": value})
                observed[path] = (
                    _error_outcome_count(services, aid),
                    _alarm_messages(services, aid),  # nothing should be scheduled
                )
            assert observed["sim"] == observed["run"] == (1, [])
        finally:
            stop_services(services)


def test_shortcut_note_diary_params_coerce_same_state() -> None:
    """Numeric/boolean note and diary params coerce identically on both paths."""
    batch = [
        {"create_note": {"title": 123, "content": True}},
        {"write_diary": {"content": 42}},
    ]
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"shortcut-coerce-{path}").agent_id
                _drive(services, aid, path, batch)
                observed[path] = (
                    _note_states(services, aid), _diary_contents(services, aid),
                )
            assert observed["sim"] == observed["run"] == (
                [("123", "True")], ["42"],
            )
        finally:
            stop_services(services)
