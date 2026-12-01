"""An unrecognized `command` value rejects identically on both paths (#580).

For a well-formed block whose ``command`` names nothing (a model typo, an
unknown name), the simulator emits a bounded ``Unknown command`` error and
records it as an assistant past action, while production used to skip the
block silently and let ``run()`` persist the raw JSON as a free-form
``summary="response"`` row. The runner now consumes the block, emits the
shared ``unknown_command_error`` payload in-turn and records the same row,
so the malformed block can never re-enter the rebuilt history. Slash-prefixed
names stay inert on both paths — as the same unknown error, not an alias.

Observation smokes: structural facts only (consumed residual, in-turn kind,
stored error row), never rendered wording, ids or timestamps.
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

UNKNOWN = {"command": "unknownxyz"}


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


def _assistant_errors(services: dict, aid: str) -> list[dict]:
    out = []
    for r in services["past_actions_svc"].get_recent_actions(aid, 50):
        if r.role != "assistant":
            continue
        try:
            payload = json.loads(r.content or "")
        except (ValueError, TypeError):
            continue
        if isinstance(payload, dict) and "error" in payload:
            out.append(payload)
    return out


def test_whole_input_unknown_command_matches() -> None:
    """Parity (#580): same in-turn error, same stored row, no raw residue."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            sim_aid = services["agent_mgr"].create_agent(name="sim-unknown").agent_id
            sim_results = dispatch(services, sim_aid, UNKNOWN)
            sim_errs = [r for r in sim_results if r.get("type") == "error"]
            assert len(sim_errs) == 1
            assert sim_errs[0]["error"] == "Unknown command: unknownxyz"

            run_aid = services["agent_mgr"].create_agent(name="run-unknown").agent_id
            agent = services["agent_mgr"].get_agent(run_aid)
            response, _wait, visible, _only = _runner(services)._handle_commands_in_order(
                json.dumps(UNKNOWN), agent, run_aid)
            run_errs = [v for v in visible if v.get("command") == "error"]
            assert len(run_errs) == 1
            assert run_errs[0]["data"] == sim_errs[0]

            # Consumed on the runner: nothing left for run()'s free-form row.
            assert response.strip() == ""
            assert _assistant_errors(services, run_aid) == _assistant_errors(services, sim_aid)
        finally:
            stop_services(services)
