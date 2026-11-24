"""Smoke: rejected command blocks under the strict simulator-as-contract rule.

agent.md (Testing rules) requires ``sim_agent_service/simulator.py::_dispatch``
to accept exactly what ``core/agent/runner.py`` accepts. The four owned parity
edges are already pinned by sibling files; this one observes a structural seam
they miss: when a command is *recognized but rejected* (required fields absent),
the simulator consumes the submitted block while the runner leaves it in its
returned response. On a full ``AgentRunner.run`` that leftover becomes an extra
free-form assistant past action the simulator never records.

The drift test is xfail (strict=False) so a core fix flips it to XPASS; the
passing test confirms neither path mutates domain state for those rejections.
Observations are response containment and stored row counts — never wording.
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

REJECTED = [
    {"command": "set_alarm"},                                  # missing time
    {"command": "edit_note"},                                  # missing note_id/content
    {"command": "delete_note"},                                # missing note_id
    {"command": "reset_note_lifetime"},                        # missing note_id/max
    {"command": "config"},                                     # missing max_past_actions
    {"command": "write_diary"},                                # missing content
]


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
        endpoint_mgr=None,  # command handling never calls the LLM
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _drive(services: dict, aid: str, path: str, raw: str):
    if path == "sim":
        return dispatch(services, aid, raw)
    agent = services["agent_mgr"].get_agent(aid)
    response, _wait, _visible, _only = _runner(services)._handle_commands_in_order(
        raw, agent, aid)
    return response


@pytest.mark.xfail(
    reason="P0 drift: runner leaves rejected command JSON in its response "
           "(core/agent/runner.py:494-499, 329-342, 377-436); simulator consumes it",
    strict=False,
)
@pytest.mark.parametrize("payload", REJECTED, ids=lambda p: p["command"])
def test_rejected_command_block_consumed_on_both_paths(payload: dict) -> None:
    """The same rejected command must not survive in one path's response."""
    raw = json.dumps(payload)
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"rejected-{payload['command']}-{path}").agent_id
                outcome = _drive(services, aid, path, raw)
                if path == "sim":
                    # An emitted error/result carries no copy of the raw block.
                    observed[path] = any(
                        r.get("type") in ("result", "error") and raw in json.dumps(r)
                        for r in outcome
                    )
                else:
                    observed[path] = raw in outcome
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)


def test_rejected_commands_leave_domain_state_unchanged_on_both_paths() -> None:
    """Control: regardless of the response seam, no domain rows are created."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                state = []
                for payload in REJECTED:
                    aid = services["agent_mgr"].create_agent(
                        name=f"rejected-state-{payload['command']}-{path}").agent_id
                    _drive(services, aid, path, json.dumps(payload))
                    state.append((
                        len(services["alarm_svc"].list_alarms(aid)),
                        len(services["notes_manager"].list_notes(aid)),
                        len(services["diary_svc"].list_entries(aid)),
                    ))
                observed[path] = state
            assert observed["sim"] == observed["run"]
            assert all(row == (0, 0, 0) for row in observed["run"])
        finally:
            stop_services(services)
