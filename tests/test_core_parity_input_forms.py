"""Simulator <-> runner parity for command-name forms with frozen core.

agent.md makes the simulator the contract: ``_dispatch`` must accept exactly
what ``AgentRunner._handle_commands_in_order`` accepts, and both must leave the
same observable state. Main's core does not strip leading slashes, so slash
names are inert on both paths; this file also pins defensive non-string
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


def test_leading_slash_note_diary_is_inert_on_both_paths() -> None:
    """Slash-prefixed note/diary names create no state on either path."""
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
                observed[path] = _domain_state(services, aid)
            assert observed["sim"] == observed["run"] == (0, 0, 0, [])
        finally:
            stop_services(services)


def test_leading_slash_open_execute_is_inert_on_both_paths() -> None:
    """Slash-prefixed open + execute leave no app tab on either path."""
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
                observed[path] = _domain_state(services, aid)
            assert observed["sim"] == observed["run"] == (0, 0, 0, [])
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
