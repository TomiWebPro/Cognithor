"""Mixed-prose diary commands leak an internal marker into runner past actions (#250).

agent.md Testing rule 3 makes the simulator the contract: the same prose +
embedded ``write_diary`` turn must leave the same observable
``__past_actions__`` world on both dispatch paths. The simulator records only
the clean structured diary result. Production injects an internal
``[write_diary result] `` marker into the returned ``response``, strips it only
from a *local* ``residual`` copy, and — when trailing prose keeps
``result_only`` False — ``AgentRunner.run()`` persists that marked response
verbatim as an extra assistant past action (open issue #250).

These are observation smokes: structural facts only (presence of the marker
token and row shapes), never rendered wording, ids or timestamps. The drift is
pinned as a KNOWN BASELINE so a core fix that strips the marker from the
*returned* response can flip the runner assertions to parity.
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

MIXED = ('Here is what I did. '
         '{"command":"write_diary","content":"MARKER-SEED"} done.')
MARKER = "[write_diary result]"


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
    """Every persisted assistant past-action payload for the agent."""
    return [r.content for r in
            services["past_actions_svc"].get_recent_actions(agent_id, 50)
            if r.role == "assistant"]


def test_simulator_records_only_the_clean_diary_result() -> None:
    """Control: the simulator's mixed-prose turn stores no internal marker."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            aid = services["agent_mgr"].create_agent(
                name="diary-marker-sim").agent_id
            results = dispatch(services, aid, MIXED)

            # One structured diary result, one free-form prose row — neither
            # carrying the runner's internal plumbing marker.
            data = [r["data"] for r in results
                    if r.get("command") == "write_diary" and r.get("type") == "result"]
            assert len(data) == 1
            assert data[0]["success"] is True
            rows = _assistant_rows(services, aid)
            assert any('"type": "diary"' in _readable(r) for r in rows)
            assert all(MARKER not in r for r in rows)
        finally:
            stop_services(services)


def _readable(payload: str) -> str:
    """Decode a past-action JSON payload to a searchable string."""
    try:
        value = json.loads(payload)
    except (ValueError, TypeError):
        return payload
    return json.dumps(value)


def test_runner_returns_marker_that_run_would_persist() -> None:
    """KNOWN BASELINE (#250): `result_only` is False and the marker survives.

    ``_handle_commands_in_order`` returns a response still containing the
    internal marker; the mixed trailing prose makes ``result_only`` False, so
    ``run()`` records that response verbatim. Replicate that one recording step
    here and read it back: the runner gains an extra marked assistant row the
    simulator never writes. A core fix that strips the marker from the returned
    response should make both sides marker-free.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            aid = services["agent_mgr"].create_agent(
                name="diary-marker-run").agent_id
            agent = services["agent_mgr"].get_agent(aid)
            runner = _runner(services)

            response, _wait, _visible, result_only = \
                runner._handle_commands_in_order(MIXED, agent, aid)

            assert result_only is False
            assert MARKER in response

            # The exact step `run()` takes at runner.py:190-195.
            services["past_actions_svc"].record_action(
                aid, "assistant", response, summary="response",
                time_svc=services.get("time_svc"))
            marked = [r for r in _assistant_rows(services, aid) if MARKER in r]
            assert len(marked) == 1
            assert "Here is what I did." in marked[0]
        finally:
            stop_services(services)
