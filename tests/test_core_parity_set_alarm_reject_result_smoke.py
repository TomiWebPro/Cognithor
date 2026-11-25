"""set_alarm rejection: same stored error state, divergent in-turn result label.

agent.md (Testing rules) makes the simulator the contract: the same command on
``_dispatch`` and ``AgentRunner._handle_commands_in_order`` must leave the same
world and show the same outcome to a human stepping through. Siblings pin the
missing-time and clamp outcomes; the seam left unobserved is an *unparseable*
time value. Both paths record the same bounded error as an assistant past action
and create no alarm, but the in-turn result label diverges: simulator.py:964
emits ``{"type": "error", "command": "set_alarm", ...}`` while every other
simulator error branch (and runner.py:642, ``{"command": "error", ...}``) uses
``error`` — so a human rehearsing sees a different result label than production.

Observations are the error past-action payload keys, alarm count and the result
label (structure), never the wording of an error message. State parity passes;
the result-label case is a non-strict xfail so a symmetric fix flips it to XPASS.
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

BAD_TIME = "not-a-time"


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
        endpoint_mgr=None,
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _drive(services: dict, aid: str, path: str):
    payload = {"command": "set_alarm", "time": BAD_TIME}
    if path == "sim":
        return dispatch(services, aid, payload), []
    agent = services["agent_mgr"].get_agent(aid)
    _response, _wait, visible, _only = _runner(services)._handle_commands_in_order(
        json.dumps(payload), agent, aid)
    return [], visible


def _error_state(services: dict, aid: str) -> tuple:
    """The assistant error past-action payload keys plus the stored alarm count."""
    payloads = []
    for row in services["past_actions_svc"].get_recent_actions(aid, 50):
        if row.role != "assistant":
            continue
        try:
            value = json.loads(row.content)
        except (ValueError, TypeError):
            continue
        if isinstance(value, dict) and "error" in value:
            payloads.append(tuple(sorted(value.keys())))
    return payloads, len(services["alarm_svc"].list_alarms(aid))


def _error_labels(results: list[dict], visible: list[dict]) -> tuple:
    """The command label of the in-turn error outcome on each path."""
    sim = [r.get("command") for r in results if r.get("type") == "error"]
    run = [v.get("command") for v in visible
           if isinstance(v.get("data"), dict) and "error" in v["data"]]
    return tuple(sim), tuple(run)


def test_invalid_time_same_stored_error_state() -> None:
    """Both paths record one error past action and create no alarm."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"reject-{path}").agent_id
                _drive(services, aid, path)
                observed[path] = _error_state(services, aid)
            assert observed["sim"] == observed["run"] == ([("error",)], 0)
        finally:
            stop_services(services)


@pytest.mark.xfail(
    strict=False,
    reason=("simulator.py:964 labels the invalid-time result with "
            "command='set_alarm' while runner.py:642 (and every other sim error "
            "branch) uses command='error', so the in-turn result label diverges"),
)
def test_invalid_time_same_in_turn_result_label() -> None:
    """A human should see the same error-result label on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"label-{path}").agent_id
                results, visible = _drive(services, aid, path)
                observed[path] = _error_labels(results, visible)
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)
