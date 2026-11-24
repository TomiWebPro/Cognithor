"""Parity: command outcomes surface as an in-turn result on both paths.

The simulator emits a ``{"type": "result", "command": ...}`` payload for config
(simulator.py:675), set_alarm (:909), wait (:971) and create_note (:706), among
others. The runner only populates ``visible_results`` for write_diary and
list_diary (runner.py:486, :522) and returns ``command_results`` solely when
that list is non-empty (runner.py:252). For every other command the production
caller gets no in-turn result while a human in the simulator does.

Observations are result *command names* only — never wording, ids or timings.
The diary control passes; the other four cases are non-strict xfails so a fix
that mirrors the result payloads flips them to XPASS.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler
from sim_agent_service.simulator import _dispatch

FUTURE = "2099-01-01T00:00:00+00:00"

RESULT_CASES = [
    ("config", {"command": "config", "max_past_actions": 8}),
    ("set_alarm", {"command": "set_alarm", "time": FUTURE, "message": "m"}),
    ("wait", {"command": "wait", "duration": 1}),
    ("create_note", {"command": "create_note", "title": "t", "content": "c"}),
]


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


def _result_commands(services: dict, aid: str, path: str, payload: dict) -> list[str]:
    """Command names of in-turn results surfaced on each path."""
    if path == "sim":
        agent = services["agent_mgr"].get_agent(aid)
        results = _dispatch(json.dumps(payload), services, aid, agent=agent)
        return [r.get("command") for r in results if r.get("type") == "result"]
    agent = services["agent_mgr"].get_agent(aid)
    _, _, visible_results, _ = _runner(services)._handle_commands_in_order(
        json.dumps(payload), agent, aid)
    return [r.get("command") for r in visible_results]


def test_write_diary_result_same_on_both_paths() -> None:
    """Control: the one command that already mirrors its result on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"diary-res-{path}").agent_id
                observed[path] = _result_commands(
                    services, aid, path,
                    {"command": "write_diary", "content": "entry"})
            assert observed["sim"] == observed["run"] == ["write_diary"]
        finally:
            stop_services(services)


@pytest.mark.parametrize("command,payload", RESULT_CASES, ids=[c for c, _ in RESULT_CASES])
@pytest.mark.xfail(
    strict=False,
    reason=("the simulator emits an in-turn result for these commands but the "
            "runner populates visible_results only for diary commands "
            "(runner.py:486, :522), so command_results differ by path"),
)
def test_command_result_same_on_both_paths(command: str, payload: dict) -> None:
    """Every command the simulator reports must be reported by the runner too."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"res-{command}-{path}").agent_id
                if command == "config":
                    services["agent_mgr"].update_agent(
                        aid, agent_can_change_max_past_actions=True)
                observed[path] = _result_commands(services, aid, path, payload)
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)
