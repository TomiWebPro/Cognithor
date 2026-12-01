"""Runner executes escaped-quote commands embedded in prose; simulator rejects them (#336).

``agent.md`` Testing rule 3 makes the simulator the contract and calls acceptance
drift a P0 bug. For model output that embeds a command in ordinary prose with its
JSON quotes backslash-escaped, the two paths disagree. The simulator unescapes
the whole input into ``clean`` but, on a parse failure, feeds the original
``raw`` text to its embedded extractor (simulator.py:473-480) and reports
"Nothing matched". The production runner applies the same unescape under a guard
and then brace-scans the unescaped text (runner.py:341-346), so the embedded
command actually executes. The human rehearsing the wire form sees no action;
the live agent performs a real wait with different history (open issue #336).

These are observation smokes: structural facts only (result shapes and whether
a wait outcome is surfaced), never rendered wording, ids or timestamps. The
drift is pinned as a KNOWN BASELINE so making the simulator's embedded path use
the same normalized text can flip the runner assertion to parity.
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

# A model can plausibly emit this: a command in prose with escaped JSON quotes.
# Tiny duration keeps the observed wait outcome structurally identical without
# any real delay on either path.
TURN = r'Please run {\"command\": \"wait\", \"duration\": 0.01} thanks'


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


def test_simulator_executes_the_escaped_embedded_block() -> None:
    """Parity (#336): the simulator executes the escaped block like production.

    The embedded extractor reads the same normalized text the runner
    brace-scans, so the embedded ``wait`` dispatches on both paths with the
    same outcome and history rows — no "Nothing matched" anywhere.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            stop_services(services)
            results = dispatch(services, aid, TURN)

            waits = [r for r in results if r.get("command") == "wait"]
            assert len(waits) == 1
            assert waits[0]["data"]["status"] == "finished_waiting"
            # No rejection is persisted on either path.
            assistant = _assistant_rows(services, aid)
            assert not any(json.loads(c).get("error") ==
                           "Nothing matched with the available command"
                           for c in assistant if c and c.startswith("{"))
            assert any(json.loads(c).get("status") == "finished_waiting"
                       for c in assistant if c and c.startswith("{"))
        finally:
            stop_services(services)


def test_runner_executes_the_escaped_embedded_block() -> None:
    """Control (#336, unchanged): the runner executes the escaped block.

    The runner unescapes the whole response and brace-scans it, finding the
    embedded ``wait`` and emitting a ``wait`` result. The simulator test above
    now asserts the identical outcome, closing the drift.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            stop_services(services)
            agent = services["agent_mgr"].get_agent(aid)
            response, wait_seconds, visible, _result_only = \
                _runner(services)._handle_commands_in_order(TURN, agent, aid)

            waits = [r for r in visible if r.get("command") == "wait"]
            assert len(waits) == 1
            assert waits[0]["data"]["status"] == "finished_waiting"
            assert wait_seconds == 0.01
        finally:
            stop_services(services)
