"""Simulator <-> runner parity for time-command outcomes.

The runner and ``_dispatch`` drive the same simulated clock, so a failed or
coerced time command must leave the same observable state on both paths. This
file closes the gap for the empty-``time`` branch of ``wait_until`` and pins the
past-time / ``time_type`` cases that already agree (regression controls).

Outcomes are compared as structured past-action rows, never as message wording
(agent.md Testing rules). The known drift is xfail with its issue number.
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

FUTURE = "2099-01-01T00:00:00+00:00"
PAST = "2001-01-01T00:00:00+00:00"


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (harness artifact, see sibling file)."""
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


def _fresh_agent(services: dict, name: str) -> str:
    return services["agent_mgr"].create_agent(name=name).agent_id


def _outcomes(services: dict, agent_id: str) -> list[dict]:
    rows = services["past_actions_svc"].get_recent_actions(agent_id, 50)
    parsed = []
    for r in rows:
        if r.role != "assistant":
            continue
        try:
            parsed.append(json.loads(r.content))
        except (ValueError, TypeError):
            parsed.append({"raw": r.content})
    return parsed


def _drive(services: dict, agent_id: str, path: str, payload: dict):
    if path == "sim":
        dispatch(services, agent_id, payload)
    else:
        agent = services["agent_mgr"].get_agent(agent_id)
        _runner(services)._handle_commands_in_order(json.dumps(payload), agent, agent_id)


def _both_paths(services: dict, prefix: str, payload: dict) -> dict:
    observed = {}
    for path in ("sim", "run"):
        aid = _fresh_agent(services, f"{prefix}-{path}")
        _drive(services, aid, path, payload)
        observed[path] = _outcomes(services, aid)
    return observed


@pytest.mark.xfail(reason="known drift #165: empty wait_until time records a different error outcome in each path", strict=False)
def test_wait_until_empty_time_same_outcome() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = _both_paths(services, "wait-empty", {"command": "wait_until", "time": ""})
            assert observed["sim"] == observed["run"]
            assert len(observed["sim"]) == 1
        finally:
            stop_services(services)


def test_past_time_commands_record_same_error_state() -> None:
    """Control: past-time set_alarm / wait_until agree on the recorded outcome."""
    for payload in (
        {"command": "set_alarm", "time": PAST},
        {"command": "wait_until", "time": PAST},
    ):
        with tempfile.TemporaryDirectory() as tmp:
            services, _ = make_services(Path(tmp))
            try:
                observed = _both_paths(services, "past-time", payload)
                assert observed["sim"] == observed["run"]
                assert len(observed["sim"]) == 1
            finally:
                stop_services(services)


def test_set_alarm_time_type_persists_same_state() -> None:
    """Control: valid and bogus time_type values coerce identically on both paths."""
    for time_type, expected in (("real", "real"), ("nonsense", "agent")):
        with tempfile.TemporaryDirectory() as tmp:
            services, _ = make_services(Path(tmp))
            try:
                persisted = {}
                for path in ("sim", "run"):
                    aid = _fresh_agent(services, f"time-type-{path}")
                    _drive(services, aid, path, {
                        "command": "set_alarm", "time": FUTURE, "time_type": time_type,
                    })
                    persisted[path] = [a["time_type"] for a in services["alarm_svc"].list_alarms(aid)]
                assert persisted["sim"] == persisted["run"] == [expected]
            finally:
                stop_services(services)
