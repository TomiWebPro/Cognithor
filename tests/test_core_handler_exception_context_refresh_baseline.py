"""Handler-exception `execute` refreshes context in the simulator but not the runner (#275).

``agent.md`` Testing rule 3 makes the simulator the contract: the same turn
must leave the same observable result sequence on both dispatch paths. When an
installed app's handler raises during ``execute``, both paths isolate the fault
into the same bounded error result and assistant past action — but only the
simulator appends a ``{"type":"context","content":...}`` row (simulator.py:669);
the production runner returns at ``runner.py:902`` with no in-turn context row
(open issue #275). The human rehearsing the fault therefore sees a fresh world
snapshot the production model never receives that turn.

These are observation smokes: structural facts only (result/row shapes and
whether a context row is present), never rendered wording, ids or timestamps.
The drift is pinned as a KNOWN BASELINE so entering the branch on both paths
can flip the runner assertion to parity.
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

APP = "answer"
TURN = json.dumps({"command": "execute", "app_id": APP, "action": {"op": "x"}})


class _BoomHandler:
    """A minimal installed-app handler whose execute always faults."""

    def execute(self, action: dict) -> dict:
        raise RuntimeError("boom")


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


def _faulting_handler(services: dict, agent_id: str) -> None:
    """Install APP for the agent, then swap in a handler that raises."""
    stop_services(services)
    install_app(services, agent_id, APP)
    services["app_tab_mgr"]._handlers[APP] = _BoomHandler()


def test_simulator_returns_a_refreshed_context_after_the_fault() -> None:
    """Control: the simulator surfaces one bounded error result + a context row."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            _faulting_handler(services, aid)
            results = dispatch(services, aid, TURN)

            data = [r["data"] for r in results
                    if r.get("type") == "result" and r.get("command") == "execute"]
            assert len(data) == 1
            assert data[0]["success"] is False
            assert "error" in data[0]
            # A fresh world snapshot is returned in the same result sequence ...
            assert len([r for r in results if r.get("type") == "context"]) == 1
        finally:
            stop_services(services)


def test_runner_omits_the_context_row_after_the_fault() -> None:
    """KNOWN BASELINE (#275): the runner returns only the error, no context.

    ``_handle_commands_in_order`` mirrors the simulator's bounded error result
    but the handler-exception branch returns without appending a
    ``{"type":"context"}`` row. Reading ``visible_results`` back shows the
    single error outcome and no refreshed world — the exact divergence the
    issue names. A fix that appends the canonical context payload on this
    branch must flip this assertion to parity with the simulator.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            _faulting_handler(services, aid)
            agent = services["agent_mgr"].get_agent(aid)
            _response, _wait, visible, _result_only = \
                _runner(services)._handle_commands_in_order(TURN, agent, aid)

            errs = [r["data"] for r in visible
                    if r.get("command") == "error" and "data" in r]
            assert len(errs) == 1
            assert errs[0]["success"] is False
            assert "error" in errs[0]
            # ... but the refreshed world the simulator emits is absent here.
            assert not [r for r in visible if r.get("type") == "context"]
        finally:
            stop_services(services)
