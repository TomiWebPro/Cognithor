"""Observation commands embedded in prose execute on both paths (#579).

Agent.md rule 3 makes ``_dispatch`` accept exactly what production
``AgentRunner`` accepts. Both paths normalize identically and scan ordinary
prose for embedded ``{...}`` blocks — but the simulator's embedded extractor
filtered on a narrower membership set that omitted the observation/REPL
commands ``context``/``tabs``/``apps``/``help``/``quit``/``exit`` (added to
the runner for #280). A model wrapping ``{"command":"tabs"}`` in prose saw
``Nothing matched`` in rehearsal while production executed it. Both paths
now filter on one shared ``RECOGNIZED_COMMANDS`` set.

Observation smokes: structural facts only (result kinds, no rejection row),
never rendered wording, ids or timestamps. ``quit``/``exit`` are excluded
from the embedded matrix: whole-input ``quit`` is a REPL control signal on
the simulator and a silent consume in production by design (#280).
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from core.agent import command_input
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

EMBEDDED = {c: f"Sure thing! {json.dumps({'command': c})} hope that helps"
            for c in ("context", "tabs", "apps", "help")}
EMBEDDED_SHORTCUTS = {
    "list_tabs": f"Done: {json.dumps({'list_tabs': 1})} ok",
    "list_apps": f"Done: {json.dumps({'list_apps': 1})} ok",
}


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (shared harness artifact)."""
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


def _rejections(services: dict, aid: str) -> list[str]:
    out = []
    for r in services["past_actions_svc"].get_recent_actions(aid, 50):
        if r.role != "assistant":
            continue
        try:
            payload = json.loads(r.content or "")
        except (ValueError, TypeError):
            continue
        if isinstance(payload, dict) and payload.get("error") == \
                "Nothing matched with the available command":
            out.append(r.content)
    return out


@pytest.mark.parametrize("command,raw", sorted(EMBEDDED.items()))
def test_embedded_observation_command_executes_on_both_paths(command: str, raw: str) -> None:
    """Parity (#579): prose-wrapped observation commands are accepted twice."""
    from sim_agent_service import simulator
    assert command in simulator._RECOGNIZED_EMBEDDED_COMMANDS
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            # Simulator path: the observation executes, nothing is rejected.
            sim_aid = services["agent_mgr"].create_agent(name=f"sim-{command}").agent_id
            results = dispatch(services, sim_aid, raw)
            assert not _rejections(services, sim_aid)
            assert any(r.get("command") == command or r.get("type") in ("context", "help")
                       or (r.get("type") == "result" and r.get("command") in ("tabs", "apps"))
                       for r in results), results
            # Runner path: the block is consumed and surfaced, never prose.
            run_aid = services["agent_mgr"].create_agent(name=f"run-{command}").agent_id
            agent = services["agent_mgr"].get_agent(run_aid)
            response, _wait, visible, _only = _runner(services)._handle_commands_in_order(
                raw, agent, run_aid)
            assert any(v.get("command") == command for v in visible), visible
            assert response.strip() == ""
        finally:
            stop_services(services)


@pytest.mark.parametrize("name,raw", sorted(EMBEDDED_SHORTCUTS.items()))
def test_embedded_shortcut_observation_executes_on_both_paths(name: str, raw: str) -> None:
    """Parity (#579): shortcut forms normalize before the membership test."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            sim_aid = services["agent_mgr"].create_agent(name=f"sim-{name}").agent_id
            dispatch(services, sim_aid, raw)
            assert not _rejections(services, sim_aid)
            run_aid = services["agent_mgr"].create_agent(name=f"run-{name}").agent_id
            agent = services["agent_mgr"].get_agent(run_aid)
            response, _wait, visible, _only = _runner(services)._handle_commands_in_order(
                raw, agent, run_aid)
            assert visible, "shortcut block was not consumed by the runner"
            assert response.strip() == ""
        finally:
            stop_services(services)


def test_recognized_set_is_shared() -> None:
    """Leverage (#579): one frozenset backs both dispatch paths."""
    from sim_agent_service import simulator
    assert simulator._RECOGNIZED_EMBEDDED_COMMANDS is command_input.RECOGNIZED_COMMANDS
    assert isinstance(command_input.RECOGNIZED_COMMANDS, frozenset)
    for name in ("context", "tabs", "apps", "help", "quit", "exit"):
        assert name in command_input.RECOGNIZED_COMMANDS
