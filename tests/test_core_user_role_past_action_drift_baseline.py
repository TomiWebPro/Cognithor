"""Neither path persists a per-command `YOU:` row after the #277 fix.

``agent.md`` Testing rule 3 makes the simulator the contract: the same turn
must leave the same observable ``__past_actions__`` world on both dispatch
paths. The simulator used to persist an extra ``"user"``-role row before each
command outcome (simulator.py user record_action calls); production records
only ``"assistant"`` rows and never a user row. ``core/past_action/past_actions.py``
renders ``role == "user"`` as ``YOU``, so a rehearsing human accumulated an
extra row per command and lost older outcomes roughly twice as fast as the
live agent (issue #277, now fixed).

These are observation smokes: structural facts only (row role and parsed
payload shape), never rendered wording, ids or timestamps. Both paths now
assert the parity contract.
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

TURN = json.dumps({"command": "wait", "duration": 1})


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


def _user_rows(services: dict, agent_id: str) -> list[str]:
    """Every persisted user-role past-action payload for the agent."""
    return [r.content for r in
            services["past_actions_svc"].get_recent_actions(agent_id, 50)
            if r.role == "user"]


def test_simulator_records_no_user_row_for_the_command() -> None:
    """Parity (#277): the structured command persists no user-role row.

    Production never writes per-command user history, so the simulator no
    longer does either — rehearsed history is byte-identical. The command is
    still observable in-turn; only the persisted ``YOU`` row is gone.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            stop_services(services)
            dispatch(services, aid, TURN)

            assert _user_rows(services, aid) == []
            # The outcome is still persisted as an assistant row.
            assert any(r.role == "assistant" for r in
                       services["past_actions_svc"].get_recent_actions(aid, 50))
        finally:
            stop_services(services)


def test_runner_records_no_user_row_for_the_same_command() -> None:
    """Parity (#277): the runner never persists a user-role row either.

    Drive the identical structured command through ``_handle_commands_in_order``
    and replicate ``run()``'s recording of the residual response, then read the
    world back: the outcome is persisted as assistant rows only, matching the
    simulator's fixed contract above.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            stop_services(services)
            agent = services["agent_mgr"].get_agent(aid)
            response, _wait, _visible, result_only = \
                _runner(services)._handle_commands_in_order(TURN, agent, aid)

            # The exact step `run()` takes at runner.py:206-212.
            if response and response.strip() and not result_only:
                services["past_actions_svc"].record_action(
                    aid, "assistant", response, summary="response",
                    time_svc=services.get("time_svc"))

            # The command was consumed and recorded ... as assistant rows only.
            assert any(r.role == "assistant" for r in
                       services["past_actions_svc"].get_recent_actions(aid, 50))
            # ... with no user-role row that the simulator always writes.
            assert _user_rows(services, aid) == []
        finally:
            stop_services(services)
