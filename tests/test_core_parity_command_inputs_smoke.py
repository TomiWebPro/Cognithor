"""Smoke: the four owned command-input edges leave the same state on both paths.

agent.md (Testing rules) makes ``sim_agent_service._dispatch`` the contract: the
same command driven through it and through ``AgentRunner`` must yield the same
state. Sibling files pin each edge in isolation; this consolidated smoke drives
the four department-owned edges — set_alarm message clamp, missing-time past
action recording, leading-slash command names and note/diary param coercion —
through a single runner/simulator harness and compares the stored world each
path produces.

Observations are state we supplied (stored alarm/note/diary rows and parsed
assistant outcome payloads), never rendered wording. A missing-time command is
also the clean-error path: no alarm is created and an observable error outcome
exists on both paths.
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


def _fresh_agent(services: dict, name: str) -> str:
    return services["agent_mgr"].create_agent(name=name).agent_id


def _alarm_messages(services: dict, aid: str) -> list[str]:
    return [a["message"] for a in services["alarm_svc"].list_alarms(aid)]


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


def _compare_paths(services: dict, name: str, payload: dict, observe) -> dict:
    """Run `payload` on both paths and return each path's observed state."""
    observed = {}
    for path in ("sim", "run"):
        aid = _fresh_agent(services, f"{name}-{path}")
        _drive(services, aid, path, payload)
        observed[path] = observe(services, aid)
    assert observed["sim"] == observed["run"]
    return observed["run"]


def test_set_alarm_message_clamp_same_stored_state() -> None:
    """An over-long message is clamped to the same 500-char value on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            # A non-string long value exercises coercion + clamp together.
            message = ["m" * 100] * 8
            expected = str(message or "")[:500]
            state = _compare_paths(
                services, "clamp",
                {"command": "set_alarm", "time": FUTURE, "message": message},
                lambda s, aid: _alarm_messages(s, aid),
            )
            assert state == [expected]
            assert len(state[0]) == 500
        finally:
            stop_services(services)


def test_set_alarm_missing_time_is_a_clean_error_on_both_paths() -> None:
    """No alarm is created and one error outcome is observable on either path."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            state = _compare_paths(
                services, "no-time",
                {"command": "set_alarm", "message": "no-time", "time_type": "real"},
                lambda s, aid: (
                    _alarm_messages(s, aid),
                    [o for o in _assistant_outcomes(s, aid) if "error" in o],
                ),
            )
            assert state[0] == []          # no alarm created
            assert len(state[1]) == 1      # exactly one observable error
            assert "time" in state[1][0]["error"]
        finally:
            stop_services(services)


def test_leading_slash_set_alarm_is_inert_on_both_paths() -> None:
    """A slash-prefixed command name mutates no alarm state on either path."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            state = _compare_paths(
                services, "slash",
                {"command": "/set_alarm", "time": FUTURE, "message": "slash"},
                lambda s, aid: _alarm_messages(s, aid),
            )
            assert state == []
        finally:
            stop_services(services)


def test_note_diary_param_coercion_same_stored_state() -> None:
    """Non-string title/content and numeric diary content coerce identically."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            state = _compare_paths(
                services, "coerce",
                [
                    {"command": "create_note", "title": 42, "content": ["a", "b"],
                     "max_interactions": "7"},
                    {"command": "write_diary", "content": 12345},
                ],
                lambda s, aid: (
                    [(n["title"], n["content"], n["max_interactions"])
                     for n in s["notes_manager"].list_notes(aid)],
                    [e.content for e in s["diary_svc"].list_entries(aid)],
                ),
            )
            assert state == (
                [("42", "['a', 'b']", 7)],
                ["12345"],
            )
        finally:
            stop_services(services)
