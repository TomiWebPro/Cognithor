"""Simulator's advertised command-less `input` form is inert in production (#317).

``agent.md`` Testing rule 3 makes the simulator the contract: a human rehearsing
a documented wire form must see what the live agent sees. The simulator routes a
JSON object with no ``command`` field to ``_handle_input()`` (simulator.py:496-505),
appending a ``status: received`` result plus a bounded assistant past action. The
production runner normalizes the object, but ``input`` is not a SHORTCUTS key and
is absent from its ``recognized`` set (runner.py:339-344), so the block is skipped
and left verbatim in ``response`` — which ``run()`` persists as a free-form
assistant past action. A rehearsing human learns a clean ``input`` interaction;
the live agent silently corrupts its rolling history (open issue #317).

These are observation smokes: structural facts only (result shapes and whether
the raw block is re-recorded), never rendered wording, ids or timestamps. The
drift is pinned as a KNOWN BASELINE so either contract choice (consume the form
on both paths, or make it inert on both) can flip the runner assertions to parity.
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

TURN = json.dumps({"input": "hello world"})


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


def _assistant_rows(services: dict, agent_id: str) -> list[str]:
    """Every persisted assistant-role past-action payload for the agent."""
    return [r.content for r in
            services["past_actions_svc"].get_recent_actions(agent_id, 50)
            if r.role == "assistant"]


def test_simulator_consumes_the_input_form_and_emits_a_received_result() -> None:
    """Control: the simulator consumes the command-less object and never echoes it."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            stop_services(services)
            results = dispatch(services, aid, TURN)

            received = [r for r in results if r.get("status") == "received"]
            assert len(received) == 1
            assert received[0]["input"] == {"input": "hello world"}

            # The structured outcome is persisted, but the raw object is never
            # re-recorded verbatim as a free-form assistant action.
            assistant = _assistant_rows(services, aid)
            assert any(json.loads(c).get("status") == "received"
                       for c in assistant if c and c.startswith("{"))
            assert not [c for c in assistant if c == TURN]
        finally:
            stop_services(services)


def test_runner_consumes_the_input_form_and_matches_the_simulator() -> None:
    """#317 fixed: the runner consumes the command-less object.

    ``_handle_commands_in_order`` observes it through the shared builder,
    surfaces a ``status: received`` result and persists only the compact
    acknowledgement — never the verbatim ``{"input": ...}`` text.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            stop_services(services)
            agent = services["agent_mgr"].get_agent(aid)
            response, _wait, visible, result_only = \
                _runner(services)._handle_commands_in_order(TURN, agent, aid)

            # The block is consumed and a structured result is surfaced.
            assert response.strip() == ""
            assert result_only is False
            received = [r["data"] for r in visible if r.get("command") == "input"]
            assert len(received) == 1
            assert received[0]["status"] == "received"

            assistant = _assistant_rows(services, aid)
            assert any(json.loads(c).get("status") == "received"
                       for c in assistant if c and c.startswith("{"))
            assert TURN not in assistant  # no verbatim raw block
        finally:
            stop_services(services)
