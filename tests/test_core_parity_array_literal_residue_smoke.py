"""Real JSON-array batch input: simulator contract + observable runner residue (#243).

agent.md Testing rule 3 makes the simulator the contract: `_dispatch` accepts a
real JSON array as one submission and dispatches every element with no wrapper
text left behind. Production `AgentRunner._handle_commands_in_order` instead
scans brace-by-brace and splices each consumed block out of the response, which
leaves a literal `[,]` behind (open issue #243).

These are observation smokes, not wording snapshots. They use a real array
literal (not concatenated objects, which is what the sibling parity file
drives) and pin only structure we supplied: how many commands executed, and
whether the array punctuation survives. The runner's residue is recorded as a
KNOWN BASELINE so the drift stays visible until a core fix removes it.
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

BATCH = [
    {"command": "wait", "duration": 1},
    {"command": "wait", "duration": 1},
]
ARRAY = json.dumps(BATCH)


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


def _wait_results(results: list) -> list[dict]:
    """Pull the `wait` result payloads out of either path's result list."""
    if results and isinstance(results[0], dict):
        pairs = [(r.get("command"), r.get("data")) for r in results]
    else:
        pairs = [(r.get("command"), r.get("data")) for r in (results[2] if len(results) > 2 else [])]
    return [data for command, data in pairs if command == "wait" and isinstance(data, dict)]


def test_simulator_array_literal_runs_every_item_with_no_residue() -> None:
    """The simulator consumes the whole array and leaves no `[,]` in context."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            results = dispatch(services, agent_id, ARRAY)
            waits = _wait_results(results)
            assert len(waits) == len(BATCH)
            assert all(w.get("status") == "finished_waiting" for w in waits)

            # Observe the rebuilt context as the human would; the simulator
            # records no free-form paste of the array punctuation.
            context = json.dumps(dispatch(services, agent_id, {"command": "context"}))
            assert "[,]" not in context
        finally:
            stop_services(services)


def test_runner_array_literal_residue_is_observable() -> None:
    """KNOWN BASELINE (#243): the runner leaves `[,]` as the leftover response.

    Both commands still execute on production, but the spliced response keeps
    the array punctuation. Pinning that observable drift keeps the simulator
    contract and the production behaviour side-by-side until a core fix makes
    this residue disappear; a fixer should then flip this assertion to `not in`.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            agent = services["agent_mgr"].get_agent(agent_id)
            outcome = _runner(services)._handle_commands_in_order(ARRAY, agent, agent_id)
            response, _, results, _ = outcome

            waits = _wait_results(results)
            assert len(waits) == len(BATCH)
            assert all(w.get("status") == "finished_waiting" for w in waits)

            # The exact string the API caller receives as `response`.
            assert response == "[,]"
        finally:
            stop_services(services)
