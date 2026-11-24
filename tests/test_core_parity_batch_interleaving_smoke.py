"""Parity smoke: heterogeneous command batches across runner and simulator.

agent.md (Testing rules) makes the simulator the contract: ``_dispatch`` must
accept exactly what ``AgentRunner`` accepts and both must leave the same state.
Sibling parity files drive one family at a time (message clamp, missing-time
past actions, leading slashes, note/diary coercion). This file closes the
interleaving gap: a *single* batch mixing all four families, driven as a list
through ``_dispatch`` and as concatenated JSON blocks through
``AgentRunner._handle_commands_in_order``, must converge on the same domain
state and the same structured outcomes.

Observations are state we supplied (stored alarm/note/diary rows, ephemeral
tabs, parsed outcome payloads) — never the wording of a rendered result. The
known slash trace difference (the simulator emits an extra "Unknown command"
row) is deliberately not asserted; only the domain state it leaves behind is.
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
LATER = "2099-01-02T00:00:00+00:00"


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


def _fresh_agent(services: dict, name: str) -> str:
    return services["agent_mgr"].create_agent(name=name).agent_id


def _drive(services: dict, agent_id: str, path: str, commands: list[dict]) -> None:
    if path == "sim":
        dispatch(services, agent_id, commands)
    else:
        raw = "".join(json.dumps(c) for c in commands)
        agent = services["agent_mgr"].get_agent(agent_id)
        _runner(services)._handle_commands_in_order(raw, agent, agent_id)


def _domain_state(services: dict, agent_id: str) -> dict:
    """Only state the batch under test owns — never rendered wording."""
    return {
        "alarms": [
            (a["message"], a["time_type"])
            for a in services["alarm_svc"].list_alarms(agent_id)
        ],
        "notes": [
            (str(n["title"]), str(n["content"]), int(n["max_interactions"]))
            for n in services["notes_manager"].list_notes(agent_id)
        ],
        "diary": [str(e.content) for e in services["diary_svc"].list_entries(agent_id)],
        "tabs": sorted(
            t.app_id for t in services["app_tab_mgr"].list_open_apps(agent_id)
            if not t.is_persistent
        ),
    }


def _assistant_payloads(services: dict, agent_id: str) -> list[dict]:
    """Parsed structured assistant outcomes (user rows are path-specific noise)."""
    payloads = []
    for row in services["past_actions_svc"].get_recent_actions(agent_id, 50):
        if row.role != "assistant":
            continue
        try:
            payload = json.loads(row.content)
        except (ValueError, TypeError):
            continue
        if isinstance(payload, dict):
            payloads.append(payload)
    return payloads


def test_clamp_and_coercion_batch_same_domain_state() -> None:
    """A batch mixing clamp + note coercion + diary coercion converges."""
    commands = [
        {"command": "set_alarm", "time": FUTURE, "message": "x" * 650},
        {"command": "set_alarm", "time": LATER, "message": "short", "time_type": "real"},
        {"command": "create_note", "title": 42, "content": ["a", "b"],
         "max_interactions": "7"},
        {"command": "write_diary", "content": {"k": 1}},
    ]
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            seen = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"batch-mixed-{path}")
                _drive(services, aid, path, commands)
                seen[path] = _domain_state(services, aid)
            assert seen["sim"] == seen["run"]
            state = seen["run"]
            # list_alarms orders by alarm_time, so compare as a sorted set —
            # a real-type alarm converts to a near-now time, an agent-type one
            # keeps the far-future target.
            assert sorted((len(m), ty) for m, ty in state["alarms"]) == [
                (5, "real"), (500, "agent")]
            assert state["notes"] == [("42", "['a', 'b']", 7)]
            assert len(state["diary"]) == 1
            assert state["tabs"] == ["__note__"]
        finally:
            stop_services(services)


def test_missing_time_slash_and_wait_batch_same_domain_state() -> None:
    """A missing-time alarm + slash no-op + real wait leaves the same state."""
    commands = [
        {"command": "set_alarm", "message": "no-time"},
        {"command": "/set_alarm", "time": FUTURE, "message": "slash"},
        {"command": "wait", "duration": 0.01},
    ]
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            seen = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"batch-edges-{path}")
                _drive(services, aid, path, commands)
                seen[path] = (
                    _domain_state(services, aid),
                    [p.get("error") for p in _assistant_payloads(services, aid)
                     if p.get("error") and "Unknown" not in p["error"]],
                )
            assert seen["sim"] == seen["run"]
            state, errors = seen["run"]
            assert state == {"alarms": [], "notes": [], "diary": [], "tabs": []}
            assert len(errors) == 1
            assert "time" in errors[0]
        finally:
            stop_services(services)


def test_repeated_alarm_batch_same_structured_outcomes() -> None:
    """Multiple clamped alarms in one turn echo the same outcomes on both paths."""
    commands = [
        {"command": "set_alarm", "time": FUTURE, "message": "a" * 700},
        {"command": "set_alarm", "time": LATER, "message": "b" * 600},
    ]
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            seen = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"batch-repeat-{path}")
                _drive(services, aid, path, commands)
                seen[path] = [
                    len(p["message"])
                    for p in _assistant_payloads(services, aid)
                    if isinstance(p.get("message"), str)
                ]
            assert seen["sim"] == seen["run"] == [500, 500]
        finally:
            stop_services(services)
