"""Leading-slash names on the simulator's observation/control commands.

The frozen core recognizes only unslashed names on both paths. Sibling smokes
cover slash-prefixed tool calls (``/wait``, ``/set_alarm``, ``/execute``, ...);
this file closes the gap for the human-facing observation/control commands
(``/context``, ``/tabs``, ``/apps``, ``/help``, ``/quit``, ``/exit``). A
slash-prefixed name must leave the *same domain state* through ``_dispatch``
and ``AgentRunner._handle_commands_in_order`` and must not disturb a seeded
world on either path.

Observations are state we set — tab ids, diary rows, alarm rows — never the
wording of a rendered interface or an "Unknown command" past action.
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


def _drive(services: dict, aid: str, path: str, payload: dict):
    if path == "sim":
        return dispatch(services, aid, payload)
    agent = services["agent_mgr"].get_agent(aid)
    return _runner(services)._handle_commands_in_order(json.dumps(payload), agent, aid)


def _seed(services: dict, aid: str) -> None:
    """Build a small observable world each slash command could disturb."""
    install_app(services, aid, "list_directory")
    services["app_tab_mgr"].open_app(aid, "list_directory", tab_label="seed", params={"path": "/tmp"})
    services["diary_svc"].append_diary(aid, "seed")
    services["alarm_svc"].set_alarm(aid, FUTURE, message="seed")
    # _dispatch advances note lifetimes every submitted interaction; the bare
    # _handle_commands_in_order helper does not. Apply it to both seeded worlds
    # so the only difference left is the slash command under observation.
    services["app_tab_mgr"].advance_turn(aid, notes_manager=services["notes_manager"])


def _domain_state(services: dict, aid: str) -> dict:
    return {
        "tabs": sorted(t.app_id for t in services["app_tab_mgr"].list_open_apps(aid)
                       if not t.is_persistent),
        "diary": len(services["diary_svc"].list_entries(aid)),
        "alarms": len(services["alarm_svc"].list_alarms(aid)),
    }


@pytest.mark.parametrize("command", ["/context", "/tabs", "/apps", "/help", "/quit", "/exit"])
def test_slash_observation_command_leaves_same_domain_state(command: str) -> None:
    """A slash-prefixed observation/control name is inert and agrees across paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"slash-obs-{command}-{path}").agent_id
                _seed(services, aid)
                before = _domain_state(services, aid)
                _drive(services, aid, path, {"command": command})
                observed[path] = (before, _domain_state(services, aid))
            assert observed["sim"] == observed["run"]
            for before, after in observed.values():
                assert before == after  # neither path accepted the slash name
        finally:
            stop_services(services)


def test_unslashed_observation_command_is_simulator_only() -> None:
    """Control: the unslashed observation command performs no domain mutation."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            aid = services["agent_mgr"].create_agent(name="obs-control").agent_id
            _seed(services, aid)
            before = _domain_state(services, aid)
            results = dispatch(services, aid, {"command": "context"})
            assert any(r.get("type") == "context" for r in results)
            assert _domain_state(services, aid) == before
        finally:
            stop_services(services)
