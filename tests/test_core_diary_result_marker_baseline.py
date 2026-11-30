"""Both diary-command families leave an internal marker in runner state (#250).

agent.md Testing rule 3 makes the simulator the contract: the same mixed
prose + embedded ``list_diary`` turn must leave the same observable
``__past_actions__`` world on both dispatch paths. The sibling
``test_core_parity_diary_marker_past_action_smoke.py`` pins the
``write_diary`` half of open issue #250; this file observes the second,
unmarked half (``list_diary``, runner.py:611) plus the shared splice that keeps
the marker in the returned response (runner.py:800-803) while stripping it only
from a local ``residual``.

Observation smokes: structural facts only (marker presence, result shape,
``result_only``), never rendered wording, ids or timestamps. KNOWN BASELINE so a
core fix that strips every marker from the *returned* response flips these to
parity with the simulator.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import ROOT, dispatch, make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

MIXED_LIST = 'Let me check the diary. {"command":"list_diary"} done.'
MARKER = "[list_diary result]"
WRITER_MARKER = "[write_diary result]"
RUNNER = ROOT / "core" / "agent" / "runner.py"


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
    return [r.content for r in
            services["past_actions_svc"].get_recent_actions(agent_id, 50)
            if r.role == "assistant"]


def test_simulator_list_diary_turn_has_no_marker() -> None:
    """Control: the sim path emits a clean list_diary result, no plumbing token."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            aid = services["agent_mgr"].create_agent(
                name="diary-list-marker-sim").agent_id
            results = dispatch(services, aid, MIXED_LIST)

            data = [r["data"] for r in results
                    if r.get("command") == "list_diary" and r.get("type") == "result"]
            assert len(data) == 1
            assert isinstance(data[0].get("entries"), list)
            assert "total_count" in data[0]
            assert all(MARKER not in r for r in _assistant_rows(services, aid))
        finally:
            stop_services(services)


def test_runner_returns_a_clean_list_response_after_fix() -> None:
    """#250 fixed: the returned response carries no internal marker."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            aid = services["agent_mgr"].create_agent(
                name="diary-list-marker-run").agent_id
            agent = services["agent_mgr"].get_agent(aid)

            response, _wait, visible, result_only = \
                _runner(services)._handle_commands_in_order(MIXED_LIST, agent, aid)

            assert sum(1 for r in visible if r.get("command") == "list_diary") == 1
            # #509: prose is discarded with the consumed command, so the turn
            # is result-only and records no free-form row at all.
            assert result_only is True
            assert response == ""

            # The exact step run() takes when result_only is False.
            if response and response.strip() and not result_only:
                services["past_actions_svc"].record_action(
                    aid, "assistant", response, summary="response",
                    time_svc=services.get("time_svc"))
            marked = [r for r in _assistant_rows(services, aid) if MARKER in r]
            assert marked == []
            assert response == ""
        finally:
            stop_services(services)


def test_both_injection_sites_strip_the_returned_response() -> None:
    """#250 fixed: both diary families clean the marker before returning."""
    src = RUNNER.read_text(encoding="utf-8")
    assert ('"' + WRITER_MARKER + ' "') in src
    assert ('"' + MARKER + ' "') in src
    # The strip is applied to the returned value, not only a local copy.
    assert "cleaned" in src
    assert 'cleaned.replace(marker, "", 1)' in src
    assert "return cleaned, wait_seconds, visible_results, result_only" in src
