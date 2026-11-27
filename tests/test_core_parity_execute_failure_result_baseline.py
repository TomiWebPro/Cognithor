"""A failed ``execute`` is observable in-turn on both dispatch paths (#309).

agent.md Testing rule 3 makes the simulator the contract: the same rejected
``execute`` must leave the same in-turn result world whether a human rehearses
it through ``_dispatch`` or production handles it in ``AgentRunner``. Issue
#309 names two guard exits in ``AgentRunner._do_execute`` (app not
installed/enabled, no registered handler) that used to return ``None`` and so
never reached ``command_results``, while the simulator emitted a bounded
``error`` result with the app id. Both guards now return the bounded error dict
and the caller stamps it with ``command="error"`` (see the #239 return sites),
so this file pins that parity rather than a divergence.

Observations are structural — result kind, the bounded error payload keys and
the app id carried in the message — never rendered wording, ids or timestamps.
The sibling ``test_core_parity_execute_fault_smoke.py`` compares *stored* state
on the same failures; this file covers the separate in-turn result channel.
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

DENIED_APP = "no_such_app"
RAW = json.dumps({"command": "execute", "app_id": DENIED_APP, "action": {}})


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


def _error_result(results: list[dict]) -> dict:
    """The in-turn error row, regardless of each path's envelope key."""
    for r in results:
        if r.get("type") == "error" or r.get("command") == "error":
            return r
    raise AssertionError(f"no in-turn error result in {results}")


def test_simulator_failed_execute_emits_bounded_error_result() -> None:
    """Control: the simulator surfaces the denial and refreshes context."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            results = dispatch(services, aid, RAW)

            err = _error_result(results)
            assert err.get("app_id") == DENIED_APP
            assert isinstance(err["data"], dict)
            assert set(err["data"]) == {"error"}  # bounded: one fixed string
            assert DENIED_APP in err["data"]["error"]
            assert any(r.get("type") == "context" for r in results)
        finally:
            stop_services(services)


def test_runner_failed_execute_also_surfaces_in_turn_error() -> None:
    """Production emits the same bounded error payload (#309, no longer silent).

    A fix that regresses either ``_do_execute`` guard back to ``None`` flips this
    assertion to a missing result — the exact gap #309 recorded.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            agent = services["agent_mgr"].get_agent(aid)
            _resp, _wait, visible, _only = _runner(services)._handle_commands_in_order(
                RAW, agent, aid)

            err = _error_result(visible)
            assert isinstance(err["data"], dict)
            assert set(err["data"]) == {"error"}
            assert DENIED_APP in err["data"]["error"]
            # Both paths still persist the denial as a bounded past action.
            rows = services["past_actions_svc"].get_recent_actions(aid, 50)
            assert any(DENIED_APP in (row.content or "") for row in rows)
        finally:
            stop_services(services)
