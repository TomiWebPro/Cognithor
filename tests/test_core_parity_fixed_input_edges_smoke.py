"""Smoke: unmarked parity guards for already-fixed runner/simulator drift edges.

Several older parity tests still carry ``xfail(strict=True)`` markers for
#155/#118/#137/#165 even though the source on this branch is fixed; those
markers now silently XPASS and no longer protect the human-simulation loop.
This file re-drives the same inputs as plain, unmarked guards, plus two
message shapes (float and 4-byte astral at the 500-code-point cut) and
bare-key JSON with a long message that no sibling drives through both paths.

Observations are stored state and parsed outcome payloads (with the random
alarm id removed) — never the wording of a rendered interface.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from core.agent.command_input import NOTE_MAX_INTERACTIONS_CAP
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
        endpoint_mgr=None,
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
        raw = payload if isinstance(payload, str) else json.dumps(payload)
        dispatch(services, aid, raw)
    else:
        raw = payload if isinstance(payload, str) else json.dumps(payload)
        agent = services["agent_mgr"].get_agent(aid)
        _runner(services)._handle_commands_in_order(raw, agent, aid)


def _outcomes(services: dict, aid: str) -> list[dict]:
    """Assistant outcome payloads, with volatile alarm/note ids removed."""
    outcomes = []
    for row in services["past_actions_svc"].get_recent_actions(aid, 50):
        if row.role != "assistant":
            continue
        try:
            payload = json.loads(row.content)
        except (ValueError, TypeError):
            payload = row.content
        if isinstance(payload, dict):
            # Issue #493: note mutations now record a cause row like alarms
            # do; both ids are random per agent, so strip them for comparison.
            payload = {k: v for k, v in payload.items()
                       if k not in ("alarm_id", "note_id")}
        outcomes.append(payload)
    return outcomes


def _state(services: dict, aid: str) -> dict:
    return {
        "outcomes": _outcomes(services, aid),
        "alarms": [a["message"] for a in services["alarm_svc"].list_alarms(aid)],
        "notes": [(n["title"], n["content"], n["max_interactions"])
                  for n in services["notes_manager"].list_notes(aid)],
        "diary": [e.content for e in services["diary_svc"].list_entries(aid)],
    }


def test_missing_time_set_alarm_same_outcome() -> None:
    """#155: a missing-time set_alarm records the same assistant outcome on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            seen = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"amiss-{path}").agent_id
                _drive(services, aid, path, {"command": "set_alarm", "message": "ignored"})
                seen[path] = _state(services, aid)
            assert seen["sim"] == seen["run"]
            assert seen["run"]["alarms"] == []
            assert len(seen["run"]["outcomes"]) == 1
            assert "error" in seen["run"]["outcomes"][0]
        finally:
            stop_services(services)


def test_empty_wait_until_same_outcome() -> None:
    """#165: an empty-string wait_until time takes the same required-time branch."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            seen = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"wempty-{path}").agent_id
                _drive(services, aid, path, {"command": "wait_until", "time": ""})
                seen[path] = _outcomes(services, aid)
            assert seen["sim"] == seen["run"]
            assert len(seen["run"]) == 1 and "error" in seen["run"][0]
        finally:
            stop_services(services)


def test_max_interactions_coercion_same_note_state() -> None:
    """#137: string and container max_interactions coerce identically on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            commands = [
                {"command": "create_note", "title": "a", "content": "b", "max_interactions": "7"},
                {"command": "create_note", "title": "c", "content": "d", "max_interactions": [1]},
            ]
            seen = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"maxint-{path}").agent_id
                for payload in commands:
                    _drive(services, aid, path, payload)
                seen[path] = _state(services, aid)["notes"]
            assert seen["sim"] == seen["run"]
            assert [(title, max_int) for title, _content, max_int in seen["run"]] == [
                ("a", 7), ("c", NOTE_MAX_INTERACTIONS_CAP)]
        finally:
            stop_services(services)


def test_note_diary_nonstring_params_same_state() -> None:
    """#118: non-string note/diary payloads (incl. a second diary append) converge."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            commands = [
                {"command": "create_note", "title": ["t"], "content": {"c": 1}},
                {"command": "write_diary", "content": "first"},
                {"command": "write_diary", "content": ["a", "b"]},
            ]
            seen = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"coerce-{path}").agent_id
                for payload in commands:
                    _drive(services, aid, path, payload)
                seen[path] = _state(services, aid)
            assert seen["sim"] == seen["run"]
            assert seen["run"]["notes"] == [("['t']", "{'c': 1}", 1000)]
            assert seen["run"]["diary"] == ["first\n['a', 'b']"]
        finally:
            stop_services(services)


def test_float_and_astral_messages_same_clamped_state() -> None:
    """Float messages str-coerce; astral emoji clamp at 500 code points on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            commands = [
                {"command": "set_alarm", "time": FUTURE, "message": 3.14},
                {"command": "set_alarm", "time": FUTURE, "message": "\U0001f600" * 501},
            ]
            seen = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"msg-{path}").agent_id
                for payload in commands:
                    _drive(services, aid, path, payload)
                seen[path] = _state(services, aid)
            assert seen["sim"] == seen["run"]
            # list_alarms orders by alarm_time; both rows share the same time.
            assert sorted(seen["run"]["alarms"]) == sorted(["3.14", "\U0001f600" * 500])
        finally:
            stop_services(services)


def test_bare_key_long_message_same_clamp() -> None:
    """Bare-key JSON shorthand with a >500-char message clamps on both paths."""
    raw = '{command: "set_alarm", time: "%s", message: "%s"}' % (FUTURE, "x" * 501)
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            seen = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"bare-{path}").agent_id
                _drive(services, aid, path, raw)
                seen[path] = [len(a) for a in _state(services, aid)["alarms"]]
            assert seen["sim"] == seen["run"]
            assert seen["run"] == [500]
        finally:
            stop_services(services)
