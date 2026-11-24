"""Alarm progression: a past target with ``time_type: real`` on both paths.

The agent-clock branch rejects a target already in the past, but the real-clock
branch converts ``elapsed * ratio`` and inserts a row that is immediately due
(``core/time/alarm_service.py:54-68``). This smoke observes that untested branch
through both the simulator ``_dispatch`` and ``AgentRunner`` and checks the
same stored/due state results — it does not assert any rendered wording.
"""

from __future__ import annotations

import json
import logging
import tempfile
from datetime import datetime, timedelta, timezone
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
        endpoint_mgr=None,
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _drive(services: dict, agent_id: str, path: str, payload: dict) -> None:
    if path == "sim":
        dispatch(services, agent_id, payload)
    else:
        agent = services["agent_mgr"].get_agent(agent_id)
        _runner(services)._handle_commands_in_order(json.dumps(payload), agent, agent_id)


def _alarm_state(services: dict, agent_id: str) -> tuple:
    """Stored alarm facts + due-alarm count, independent of any message wording."""
    rows = services["alarm_svc"].list_alarms(agent_id)
    due = services["alarm_svc"].check_alarms(agent_id)
    return (
        len(rows),
        tuple((r["time_type"], r["message"]) for r in rows),
        len(due),
    )


@pytest.mark.parametrize("time_type, want_rows, want_due", [
    ("real", 1, 1),   # real clock: past target is inserted already due
    ("agent", 0, 0),  # agent clock: past target is rejected
])
def test_past_target_progression_same_on_both_paths(time_type, want_rows, want_due) -> None:
    """Same past-target command leaves the same stored/due alarm state."""
    past = (datetime.now(timezone.utc) - timedelta(seconds=30)).isoformat()
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"past-{time_type}-{path}").agent_id
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": past,
                    "time_type": time_type, "message": "m",
                })
                observed[path] = _alarm_state(services, aid)
            assert observed["sim"] == observed["run"]
            assert observed["run"][0] == want_rows
            assert observed["run"][2] == want_due
        finally:
            stop_services(services)
