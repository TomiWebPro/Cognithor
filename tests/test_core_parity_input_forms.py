"""Simulator <-> runner parity for slash-prefixed and malformed command names.

agent.md makes the simulator the contract: ``_dispatch`` must accept exactly
what ``AgentRunner._handle_commands_in_order`` accepts, and both must leave the
same observable state. The sibling parity file covers ``/wait`` and
``/set_alarm``; this file extends that same leading-slash contract (#110) to
note/diary commands and to open/execute, and pins the defensive non-string
``command`` coercion (#126) as a regression control.

Per the testing rules we compare state we supplied (stored note/diary rows,
open tabs, agent-owned alarms), never the wording of any result.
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
    """Detach accumulated root DbLogHandlers (harness artifact, see sibling file)."""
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


def _fresh_agent(services: dict, name: str) -> str:
    return services["agent_mgr"].create_agent(name=name).agent_id


def _drive(services: dict, agent_id: str, path: str, payload: dict):
    if path == "sim":
        return dispatch(services, agent_id, payload)
    agent = services["agent_mgr"].get_agent(agent_id)
    return _runner(services)._handle_commands_in_order(
        json.dumps(payload), agent, agent_id)


def _note_state(services: dict, agent_id: str):
    notes = services["notes_manager"].list_notes(agent_id)
    tabs = [
        t.tab_label for t in services["app_tab_mgr"].list_open_apps(agent_id)
        if t.app_id == "__note__"
    ]
    return [(n["title"], n["content"]) for n in notes], tabs


def _domain_state(services: dict, agent_id: str):
    """Only state the commands could create — not past-action wording/count.

    The simulator records a user/assistant pair for an unrecognized command
    while the runner records nothing, so past-action rows are deliberately not
    part of this comparison (agent.md forbids asserting wording anyway).
    """
    return (
        len(services["notes_manager"].list_notes(agent_id)),
        len(services["diary_svc"].list_entries(agent_id)),
        len(services["alarm_svc"].list_alarms(agent_id)),
        sorted(
            t.app_id for t in services["app_tab_mgr"].list_open_apps(agent_id)
            if not t.is_persistent
        ),
    )


def test_leading_slash_reaches_note_and_diary_state_both_paths() -> None:
    """A slash-prefixed (even multiply-prefixed) note/diary command mutates the
    same stored state through both dispatch paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"slash-note-{path}")
                _drive(services, aid, path, {
                    "command": "///create_note", "title": "Slash", "content": "body",
                })
                _drive(services, aid, path, {
                    "command": "/write_diary", "content": "slash-diary",
                })
                observed[path] = (
                    _note_state(services, aid),
                    [e.content for e in services["diary_svc"].list_entries(aid)],
                )
            assert observed["sim"] == observed["run"]
            assert observed["run"] == (([("Slash", "body")], ["Slash"]), ["slash-diary"])
        finally:
            stop_services(services)


def test_leading_slash_open_and_execute_same_tab_state() -> None:
    """Slash-normalized open + execute must open and update the same app tab."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"slash-tab-{path}")
                install_app(services, aid, APP)
                _drive(services, aid, path, {
                    "command": "/open", "app_id": APP,
                    "params": {"path": tmp},
                })
                _drive(services, aid, path, {
                    "command": "///execute", "app_id": APP,
                    "action": {"path": tmp},
                })
                tabs = services["app_tab_mgr"].list_open_apps(aid)
                observed[path] = sorted(t.app_id for t in tabs if not t.is_persistent)
            assert observed["sim"] == observed["run"] == [APP]
        finally:
            stop_services(services)


@pytest.mark.parametrize("command", [5, ["wait"], {"command": "wait"}])
def test_non_string_command_leaves_same_domain_state(command) -> None:
    """#126 regression control: a malformed command is tolerated identically.

    A non-string ``command`` must not crash either dispatch path or leak into
    any stored app domain state. A human driving the same bad input gets the
    same untouched world on both paths.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"badcmd-{path}")
                _drive(services, aid, path, {"command": command})
                observed[path] = _domain_state(services, aid)
            assert observed["sim"] == observed["run"] == (0, 0, 0, [])
        finally:
            stop_services(services)
