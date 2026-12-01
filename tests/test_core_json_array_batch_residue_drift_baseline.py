"""A real JSON-array batch leaves "[,]" residue on the production path (#243).

agent.md Testing rule 3 makes the simulator the contract: the same wire form
must leave the same observable trace on both dispatch paths. For a two-element
array of recognized ``wait`` commands, the simulator consumes every element and
records only bounded per-command past actions. The runner's brace scan splices
each consumed block out of the response but keeps the array punctuation, so the
residual response becomes the literal ``"[,]"``; ``result_only`` stays False and
``run()`` later writes that junk as a free-form assistant past action. The
sibling ``test_core_parity_batch_array.py`` only drives concatenated objects, so
the advertised array form was untested on the production path.

Observation smokes: structural facts only (both waits ran, the residual text,
the ``result_only`` flag, no junk on the sim path) — never rendered wording,
ids or timestamps. The divergence is pinned as a KNOWN BASELINE so a fix that
consumes the whole array can flip the residual assertion to parity.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

# The advertised wire form: two recognized commands in one JSON array.
RAW = '[{"command":"wait","duration":1},{"command":"wait","duration":2}]'
RESIDUE = "[,]"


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


def test_simulator_consumes_a_real_array_without_residue() -> None:
    """Control: the sim path runs both waits and leaves no punctuation junk."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            results = dispatch(services, aid, RAW)

            assert sum(
                1 for r in results
                if r.get("command") == "wait" and r.get("type") == "result"
            ) == 2
            rows = services["past_actions_svc"].get_recent_actions(aid, 50)
            assert not any(RESIDUE in (r.content or "") for r in rows)
        finally:
            stop_services(services)


def test_runner_consumes_whole_array_without_residue() -> None:
    """Parity (#243): the runner consumes the array like the simulator.

    Both waits run, no ``[,]`` punctuation survives in the residual, the
    response is empty so ``run()`` persists no junk free-form row, and no
    past-action row carries the wrapper text.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            agent = services["agent_mgr"].get_agent(aid)
            resp, _wait, visible, result_only = _runner(services)._handle_commands_in_order(
                RAW, agent, aid
            )

            # Both recognized commands reach the same bounded outcome.
            assert sum(1 for r in visible if r.get("command") == "wait") == 2
            # #509: the consumed turn drops the array wrapper too, matching the
            # simulator's batch handling (no free-form residual row).
            assert RESIDUE not in resp
            assert resp.strip() == ""
            assert not result_only
            rows = services["past_actions_svc"].get_recent_actions(aid, 50)
            assert not any(RESIDUE in (r.content or "") for r in rows)
        finally:
            stop_services(services)
