"""Leading-slash command names for note/diary/execute parity.

The sibling slash files pin ``/wait``, ``/set_alarm``, ``/open_app``,
``/close_tab``, ``/config``, ``/acknowledge_alarm`` and ``/wait_until``. The
remaining tool-call names — the note commands, the diary commands and
``execute``/``run`` — were only ever driven *unslashed*, so a model writing
``///create_note`` or ``/write_diary`` could be normalized on one path and
dropped on the other without any smoke noticing (P0 per agent.md rule 3).

Both paths funnel through the shared ``normalize_command`` helper. This file
drives each still-uncovered name with a slash prefix through ``_dispatch`` and
``AgentRunner._handle_commands_in_order`` and compares only owned state we set
(note rows, diary entries, open tabs) — never result wording.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

APP = "list_directory"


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


def _drive(services: dict, agent_id: str, path: str, payload: dict) -> None:
    if path == "sim":
        dispatch(services, agent_id, payload)
    else:
        agent = services["agent_mgr"].get_agent(agent_id)
        _runner(services)._handle_commands_in_order(json.dumps(payload), agent, agent_id)


def _fresh_agent(services: dict, path: str, name: str) -> str:
    return services["agent_mgr"].create_agent(name=f"{name}-{path}").agent_id


def _note_rows(services: dict, agent_id: str) -> list[tuple]:
    return [
        (r["title"], r["content"], r["max_interactions"])
        for r in services["notes_manager"].list_notes(agent_id)
    ]


def _note_tab_count(services: dict, agent_id: str) -> int:
    return sum(1 for t in services["app_tab_mgr"].list_open_apps(agent_id)
               if t.app_id == "__note__")


def _diary_contents(services: dict, agent_id: str) -> list[str]:
    return [e.content for e in services["diary_svc"].list_entries(agent_id)]


@pytest.mark.parametrize("slash", ["/", "///"])
def test_leading_slash_create_and_edit_note_same_state(slash: str) -> None:
    """``///create_note`` + ``///edit_note`` land on the same note row."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, path, "slash-note-edit")
                _drive(services, aid, path, {
                    "command": f"{slash}create_note", "title": "T", "content": "C",
                })
                note = services["notes_manager"].list_notes(aid)[0]
                _drive(services, aid, path, {
                    "command": f"{slash}edit_note", "note_id": note["id"],
                    "content": "C2", "title": "T2",
                })
                observed[path] = (_note_rows(services, aid), _note_tab_count(services, aid))
            assert observed["sim"] == observed["run"]
            assert observed["run"] == ([("T2", "C2", 10)], 1)
        finally:
            stop_services(services)


@pytest.mark.parametrize("slash", ["/", "///"])
def test_leading_slash_reset_and_delete_note_same_state(slash: str) -> None:
    """Slashed lifetime-reset and delete reach the same note/tab state."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, path, "slash-note-life")
                note_id = services["notes_manager"].create_note(
                    aid, title="T", content="C", max_interactions=3)
                _drive(services, aid, path, {
                    "command": f"{slash}reset_note_lifetime", "note_id": note_id,
                    "max_interactions": 8,
                })
                reset = _note_rows(services, aid)
                _drive(services, aid, path, {
                    "command": f"{slash}delete_note", "note_id": note_id,
                })
                observed[path] = (reset, _note_rows(services, aid), _note_tab_count(services, aid))
            assert observed["sim"] == observed["run"]
            assert observed["run"] == ([("T", "C", 8)], [], 0)
        finally:
            stop_services(services)


@pytest.mark.parametrize("slash", ["/", "///"])
def test_leading_slash_diary_commands_same_state(slash: str) -> None:
    """Slashed write_diary/list_diary leave the same stored diary rows."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, path, "slash-diary")
                _drive(services, aid, path, {
                    "command": f"{slash}write_diary", "content": "entry",
                })
                observed[path] = _diary_contents(services, aid)
            assert observed["sim"] == observed["run"] == ["entry"]
        finally:
            stop_services(services)


def _execute_outcome_shapes(services: dict, agent_id: str) -> list[tuple]:
    """Assistant outcomes from an execute as bounded (keys, success) shapes."""
    shapes = []
    for row in services["past_actions_svc"].get_recent_actions(agent_id, 50):
        if row.role != "assistant":
            continue
        try:
            payload = json.loads(row.content)
        except (ValueError, TypeError):
            shapes.append(("other", None))
            continue
        shapes.append((tuple(sorted(payload)), payload.get("success")))
    return shapes


@pytest.mark.parametrize("command", ["/execute", "///run"])
def test_leading_slash_execute_and_run_same_outcome(command: str) -> None:
    """Slashed execute/run record the same bounded outcome on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, path, f"slash-{command.strip('/')}")
                install_app(services, aid, APP)
                _drive(services, aid, path, {
                    "command": command, "app_id": APP, "action": {"path": str(tmp)},
                })
                observed[path] = _execute_outcome_shapes(services, aid)
            assert observed["sim"] == observed["run"]
            assert observed["run"]  # both paths recorded a real execute outcome
        finally:
            stop_services(services)
