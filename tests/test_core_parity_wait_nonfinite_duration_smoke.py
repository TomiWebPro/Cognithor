"""Parity: non-finite ``wait`` durations (issue #189).

The two dispatch paths use predicates that are not complements over IEEE-754
NaN. The simulator rejects only ``duration <= 0`` (so NaN is accepted), while
``AgentRunner`` accepts only ``duration > 0`` (so NaN is rejected). The same
command therefore succeeds for a human rehearsing the turn and fails for the
production agent.

Observations are outcome *shapes* recorded in ``__past_actions__`` (error vs
finished-wait vs other) — never the wording of the result and never the raw
non-finite float. A non-strict xfail documents the open drift so a fix flips it
to XPASS; the control smoke pins the already-agreeing finite cases.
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

NONFINITE = ["nan", "NaN", float("nan"), "inf", "Infinity", float("inf")]
FINITE = [0, -1, "abc", None, 0.5]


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


def _outcome_shapes(services: dict, aid: str) -> list[str]:
    """Assistant outcome kinds only — no payload wording or raw numbers."""
    shapes = []
    for row in services["past_actions_svc"].get_recent_actions(aid, 50):
        if row.role != "assistant":
            continue
        try:
            payload = json.loads(row.content)
        except (ValueError, TypeError):
            shapes.append("other")
            continue
        if "error" in payload:
            shapes.append("error")
        elif payload.get("status") == "finished_waiting":
            shapes.append("finished_waiting")
        else:
            shapes.append("other")
    return shapes


def _drive(services: dict, aid: str, path: str, duration) -> dict:
    """Return (crashed?, outcome-shapes) after one wait on one path."""
    crashed = False
    try:
        payload = {"command": "wait", "duration": duration}
        if path == "sim":
            dispatch(services, aid, payload)
        else:
            agent = services["agent_mgr"].get_agent(aid)
            _runner(services)._handle_commands_in_order(json.dumps(payload), agent, aid)
    except Exception:
        crashed = True
    return {"crashed": crashed, "outcomes": _outcome_shapes(services, aid)}


@pytest.mark.parametrize("duration", FINITE, ids=["zero", "negative", "text", "missing", "valid"])
def test_finite_duration_same_outcome_on_both_paths(duration) -> None:
    """Control: finite durations already agree on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"wait-finite-{path}").agent_id
                observed[path] = _drive(services, aid, path, duration)
            assert observed["sim"] == observed["run"]
            assert observed["run"]["crashed"] is False
            expected = "finished_waiting" if duration == 0.5 else "error"
            assert observed["run"]["outcomes"] == [expected]
        finally:
            stop_services(services)


@pytest.mark.parametrize("duration", NONFINITE,
                         ids=["nan-str", "NaN-str", "nan-float", "inf-str", "Inf-str", "inf-float"])
@pytest.mark.xfail(
    strict=False,
    reason=("known drift #189: simulator's `duration <= 0` accepts NaN while "
            "AgentRunner's `duration > 0` rejects it, so the two paths record "
            "different wait outcomes for the same command"),
)
def test_nonfinite_duration_same_outcome_on_both_paths(duration) -> None:
    """NaN (and friends) must leave the same recorded decision on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"wait-nonfinite-{path}").agent_id
                observed[path] = _drive(services, aid, path, duration)
            assert observed["sim"] == observed["run"]
            assert observed["run"]["crashed"] is False
        finally:
            stop_services(services)
