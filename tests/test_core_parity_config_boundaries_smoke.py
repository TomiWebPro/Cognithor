"""Runner <-> simulator parity: the accepted ``config`` bounds are inclusive.

``past_actions_error`` (core/agent/command_input.py:281-292) returns no error at
its inclusive endpoints, yet the suite only drives the *rejected* side of the
range (0, 2, 1001, 999999999, non-numeric) and one mid-range value (7). The
accepted boundaries MIN_PAST_ACTIONS (3) and MAX_PAST_ACTIONS_CAP (1000) were
never asserted through both dispatch paths.

As everywhere in this suite we observe state we set — the agent's stored cap,
the ``__past_actions__`` tab params and the count of structured success
outcomes — never the wording of a result.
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
        endpoint_mgr=None,  # command handling never calls the LLM
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _drive(services: dict, aid: str, path: str, payload: dict):
    agent = services["agent_mgr"].get_agent(aid)
    if path == "sim":
        return dispatch(services, aid, payload)
    return _runner(services)._handle_commands_in_order(
        json.dumps(payload), agent, aid)


def _success_outcomes(services: dict, aid: str) -> list[dict]:
    out = []
    for row in services["past_actions_svc"].get_recent_actions(aid, 50):
        if row.role != "assistant":
            continue
        try:
            payload = json.loads(row.content)
        except (TypeError, ValueError):
            continue
        if isinstance(payload, dict) and payload.get("status") == "updated":
            out.append(payload)
    return out


def _past_actions_cap(services: dict, aid: str):
    mgr = services["app_tab_mgr"]
    tab = next(t for t in mgr.list_open_apps(aid)
               if t.app_id == "__past_actions__")
    return json.loads(tab.params).get("max_past_actions")


@pytest.mark.parametrize("value", [3, 200])
def test_config_accepts_inclusive_bounds_on_both_paths(value: int) -> None:
    """Both endpoints are accepted and persisted identically on each path."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"cfg-bound-{value}-{path}",
                    agent_can_change_max_past_actions=True,
                ).agent_id
                _drive(services, aid, path, {
                    "command": "config", "max_past_actions": value,
                })
                agent = services["agent_mgr"].get_agent(aid)
                # A context build persists the effective cap into the tab params.
                services["app_tab_mgr"].get_agent_context(
                    aid, max_past_actions=agent.max_past_actions)
                outcomes = _success_outcomes(services, aid)
                observed[path] = (
                    agent.max_past_actions,
                    _past_actions_cap(services, aid),
                    len(outcomes),
                    [o.get("max_past_actions") for o in outcomes],
                )
            assert observed["sim"] == observed["run"] == (value, value, 1, [value])
        finally:
            stop_services(services)
