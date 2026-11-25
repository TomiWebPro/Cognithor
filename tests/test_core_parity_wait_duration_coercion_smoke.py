"""Parity: model-supplied ``wait`` durations that are not plain floats.

Small local models often emit a duration as a numeric string (``"5"``) or a
JSON boolean (``true``). Both dispatch paths funnel through the shared
``is_positive_duration`` helper, so a rehearsal in the simulator must accept
exactly the same inputs and record the same wait outcome as ``AgentRunner``.
The non-finite/bounds smokes cover rejection; this one pins the *accepted*
coercions that were never parametrized anywhere.

Observations are outcome structure and the recorded duration value we supplied
— never the wording of a result or a past-action line.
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
        endpoint_mgr=None,  # _handle_commands_in_order never calls the LLM
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _wait_outcomes(services: dict, aid: str) -> list:
    """Only finished-wait duration values (state we supplied), oldest first."""
    outcomes = []
    rows = services["past_actions_svc"].get_recent_actions(aid, 50)
    for row in reversed(rows):
        if row.role != "assistant":
            continue
        try:
            payload = json.loads(row.content)
        except (ValueError, TypeError):
            continue
        if payload.get("status") == "finished_waiting":
            outcomes.append(payload.get("duration_seconds"))
    return outcomes


@pytest.mark.parametrize(
    "duration, expected_seconds",
    [("5", 5.0), (True, 1.0), ("0.25", 0.25), (2, 2.0), (2.75, 2.75)],
    ids=["numeric-string", "boolean", "fraction-string", "int", "float"],
)
def test_wait_duration_coerces_identically_on_both_paths(duration, expected_seconds) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"wait-duration-{path}").agent_id
                payload = {"command": "wait", "duration": duration}
                if path == "sim":
                    dispatch(services, aid, payload)
                else:
                    agent = services["agent_mgr"].get_agent(aid)
                    _runner(services)._handle_commands_in_order(
                        json.dumps(payload), agent, aid)
                observed[path] = _wait_outcomes(services, aid)

            assert observed["sim"] == observed["run"] == [expected_seconds]
        finally:
            stop_services(services)
