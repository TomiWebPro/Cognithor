"""Runner/simulator parity: a batch that repeats each command family.

agent.md (Testing rules) makes ``sim_agent_service._dispatch`` the contract: a
turn driven through it and through ``AgentRunner._handle_commands_in_order``
must leave the same observable world. Siblings pin the four enumerated seams
(clamped ``set_alarm`` messages, missing-time past-action recording,
leading-slash command names and note/diary parameter coercion) with one command
per family; this smoke drives *two of each in a single turn* and checks that
both paths converge on the same stored state.

Observations are state we supplied — stored alarm/note/diary rows, tab set and
the shape (keys) of assistant outcomes — never rendered wording. The known
slash-trace difference is deliberately not compared; only the domain state a
slash block leaves behind is.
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

MSG = "M" * 700
CLAMPED = "M" * 500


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


def _drive(services: dict, aid: str, path: str, batch: list[dict]) -> None:
    if path == "sim":
        dispatch(services, aid, batch)
    else:
        agent = services["agent_mgr"].get_agent(aid)
        _runner(services)._handle_commands_in_order(json.dumps(batch), agent, aid)


def _domain_state(services: dict, aid: str) -> tuple:
    alarms = services["alarm_svc"].list_alarms(aid)
    notes = services["notes_manager"].list_notes(aid)
    diary = services["diary_svc"].list_diary_command_payload(aid)
    tabs = [t.app_id for t in services["app_tab_mgr"].list_open_apps(aid)
            if not t.is_persistent]
    return (
        [(len(a["message"]), a["message"] == CLAMPED, a["time_type"])
         for a in alarms],
        [(n["title"], n["content"], n["max_interactions"]) for n in notes],
        [e["content"] for e in diary["entries"]],
        sorted(tabs),
    )


def _outcome_shapes(services: dict, aid: str) -> list[tuple]:
    """Parsed assistant outcome payload key sets (structure, never wording)."""
    shapes = []
    for row in services["past_actions_svc"].get_recent_actions(aid, 100):
        if row.role != "assistant":
            continue
        try:
            value = json.loads(row.content)
        except (ValueError, TypeError):
            continue
        if isinstance(value, dict) and "type" not in value:
            shapes.append(tuple(sorted(value.keys())))
    return shapes


def _batch(future: str) -> list[dict]:
    """Each family twice; diary last so its injected marker ends the turn."""
    return [
        {"command": "set_alarm", "time": future, "message": MSG},
        {"command": "set_alarm", "time": future, "message": MSG},
        {"command": "wait_until"},
        {"command": "wait_until"},
        {"command": "/set_alarm", "time": future},
        {"command": "/set_alarm", "time": future},
        {"command": "create_note", "title": 123.5, "content": True,
         "max_interactions": 7.9},
        {"command": "create_note", "title": 123.5, "content": True,
         "max_interactions": 7.9},
        {"command": "write_diary", "content": 123.5},
        {"command": "write_diary", "content": 123.5},
    ]


def test_repeated_family_batch_same_domain_state() -> None:
    """Two rounds of every family leave identical stored state on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            future = (services["time_svc"].now()
                      + __import__("datetime").timedelta(hours=1)).isoformat()
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"repeat-{path}").agent_id
                _drive(services, aid, path, _batch(future))
                observed[path] = _domain_state(services, aid)

            assert observed["sim"] == observed["run"]
            alarms, notes, diary, tabs = observed["run"]
            assert alarms == [(500, True, "agent"), (500, True, "agent")]
            assert notes == [("123.5", "True", 7), ("123.5", "True", 7)]
            # Both writes land in the same day's diary entry; the entry holds
            # both coerced payloads, it is not two separate entries.
            assert len(diary) == 1 and diary[0].count("123.5") == 2
            assert tabs == ["__note__", "__note__"]
        finally:
            stop_services(services)


def test_repeated_family_batch_same_outcome_shape_types() -> None:
    """Each path records the same *kinds* of structured outcomes.

    Counts are deliberately not compared: the simulator also persists a user
    row per batch item, so its bounded past-action buffer can trim an older
    outcome that the runner (driven directly) still holds.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            future = (services["time_svc"].now()
                      + __import__("datetime").timedelta(hours=1)).isoformat()
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"repeat-shape-{path}").agent_id
                _drive(services, aid, path, _batch(future))
                observed[path] = sorted(set(_outcome_shapes(services, aid)))

            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)
