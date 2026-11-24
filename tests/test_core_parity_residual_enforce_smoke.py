"""Smoke: strict parity for the residual alarm-time + note/diary coercion edges.

Older parity guards for these cases are ``xfail(strict=False)``, so a regression
would only turn them into XFAIL instead of failing the suite. This file replays
the same commands through ``sim_agent_service._dispatch`` and
``AgentRunner._handle_commands_in_order`` and compares the *state* each leaves:
recorded assistant past actions, stored alarm rows, stored notes and diary
entries. It pins only edges that both paths already agree on — no wording of a
rendered message is asserted.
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


def _observe_both(services: dict, payload: dict, observe) -> dict:
    seen = {}
    for path in ("sim", "run"):
        aid = services["agent_mgr"].create_agent(name=f"parity-{path}").agent_id
        _drive(services, aid, path, payload)
        seen[path] = observe(services, aid)
    return seen


@pytest.mark.parametrize("payload", [
    {"command": "set_alarm"},
    {"command": "set_alarm", "time": ""},
    {"command": "set_alarm", "time": None},
])
def test_set_alarm_missing_time_strict_parity(payload: dict) -> None:
    """A missing/falsy set_alarm time records the same outcome and creates no alarm."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            def observe(s, aid):
                return (
                    _assistant_outcomes(s, aid),
                    [a["id"] for a in s["alarm_svc"].list_alarms(aid)],
                )

            seen = _observe_both(services, payload, observe)
            assert seen["sim"] == seen["run"]
            outcomes, alarm_ids = seen["run"]
            assert alarm_ids == []
            assert outcomes and "error" in outcomes[-1]
        finally:
            stop_services(services)


@pytest.mark.parametrize("payload", [
    {"command": "wait_until"},
    {"command": "wait_until", "time": ""},
])
def test_wait_until_missing_time_strict_parity(payload: dict) -> None:
    """A missing/empty wait_until time records the same outcome on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            seen = _observe_both(services, payload, _assistant_outcomes)
            assert seen["sim"] == seen["run"]
            assert seen["run"] and "error" in seen["run"][-1]
        finally:
            stop_services(services)


@pytest.mark.parametrize("bound", [0, -1, True, 10 ** 9, 7.9, "abc", [], None])
def test_create_note_max_interactions_extremes_same_state(bound) -> None:
    """Int-coercion of max_interactions (incl. extremes) leaves the same note row."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            payload = {
                "command": "create_note", "title": "T", "content": "C",
                "max_interactions": bound,
            }

            def observe(s, aid):
                return [
                    (dict(n)["title"], dict(n)["content"], dict(n)["max_interactions"])
                    for n in s["notes_manager"].list_notes(aid)
                ]

            seen = _observe_both(services, payload, observe)
            assert seen["sim"] == seen["run"]
            assert len(seen["run"]) == 1
        finally:
            stop_services(services)


@pytest.mark.parametrize("content", [123, True, ["a", "b"], {"k": "v"}])
def test_write_diary_nonstring_content_same_state(content) -> None:
    """Non-string diary content is str-coerced to the same stored entry on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            payload = {"command": "write_diary", "content": content}

            def observe(s, aid):
                return [e.content for e in s["diary_svc"].list_entries(aid)]

            seen = _observe_both(services, payload, observe)
            assert seen["sim"] == seen["run"]
            assert len(seen["run"]) == 1
            assert isinstance(seen["run"][0], str)
        finally:
            stop_services(services)
