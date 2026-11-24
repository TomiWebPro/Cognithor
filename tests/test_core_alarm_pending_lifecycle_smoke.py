"""Smoke: alarm progression from pending to triggered to acknowledged.

Sibling alarm smokes start from a *fired* alarm; this file observes the states
before firing and the boundary crossing itself in ``core/time/alarm_service.py``:

* a fresh pending alarm gets a bounded, crypto-random id;
* cancel/acknowledge work on a still-pending alarm, exactly once;
* both destructive accessors are owner-scoped;
* rewinding the agent clock moves the row pending -> triggered, after which
  cancel no longer applies but acknowledge still does.

One parity test drives ``acknowledge_alarm`` on a pending alarm through both
``_dispatch`` and ``AgentRunner`` so the two paths agree on the stored outcome.
Observations are stored rows, ids and counts — never rendered message wording.
"""

from __future__ import annotations

import json
import logging
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

FUTURE = "2099-01-01T00:00:00+00:00"
JUMPED_AGENT_EPOCH = "2100-01-01T00:00:00+00:00"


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


def _jump_agent_clock(services: dict) -> None:
    """Move agent-now past FUTURE without touching the stored alarm row."""
    now_real = datetime.now(timezone.utc).isoformat()
    services["time_svc"].set_config(real_epoch=now_real, agent_epoch=JUMPED_AGENT_EPOCH)


def _assistant_payloads(services: dict, aid: str) -> list[dict]:
    out = []
    for row in services["past_actions_svc"].get_recent_actions(aid, 50):
        if row.role != "assistant":
            continue
        try:
            out.append(json.loads(row.content))
        except (ValueError, TypeError):
            out.append({"raw": row.content})
    return out


def test_pending_id_shape_and_single_cancel() -> None:
    """A fresh alarm id is bounded/random; cancel removes it only once."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            alarm_id = services["alarm_svc"].set_alarm(aid, FUTURE, message="pending")
            assert re.fullmatch(r"[a-z0-9]{8}", alarm_id)
            assert not services["alarm_svc"].get_triggered_alarms(aid)
            assert [a["id"] for a in services["alarm_svc"].get_pending_alarms(aid)] == [alarm_id]
            assert services["alarm_svc"].cancel_alarm(alarm_id, aid) is True
            assert services["alarm_svc"].cancel_alarm(alarm_id, aid) is False
            assert services["alarm_svc"].list_alarms(aid) == []
        finally:
            stop_services(services)


def test_acknowledge_pending_alarm_deletes_without_triggering() -> None:
    """Acknowledging a pending alarm removes it; it never becomes triggered."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            alarm_id = services["alarm_svc"].set_alarm(aid, FUTURE, message="pending")
            assert services["alarm_svc"].acknowledge_alarm(alarm_id, aid) is True
            assert services["alarm_svc"].acknowledge_alarm(alarm_id, aid) is False
            assert services["alarm_svc"].list_alarms(aid) == []
            assert services["alarm_svc"].check_alarms(aid) == []
        finally:
            stop_services(services)


def test_cancel_and_ack_are_owner_scoped_while_pending() -> None:
    """A foreign agent cannot cancel or acknowledge another agent's alarm."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            owner = services["agent_mgr"].create_agent(name="alarm-owner").agent_id
            foreign = services["agent_mgr"].create_agent(name="alarm-foreign").agent_id
            alarm_id = services["alarm_svc"].set_alarm(owner, FUTURE, message="mine")

            assert services["alarm_svc"].cancel_alarm(alarm_id, foreign) is False
            assert services["alarm_svc"].acknowledge_alarm(alarm_id, foreign) is False
            assert [a["id"] for a in services["alarm_svc"].get_pending_alarms(owner)] == [alarm_id]

            assert services["alarm_svc"].acknowledge_alarm(alarm_id, owner) is True
            assert services["alarm_svc"].list_alarms(owner) == []
        finally:
            stop_services(services)


def test_pending_to_triggered_to_ack_progression() -> None:
    """Clock advance fires the row once; cancel then fails, acknowledge wins."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            alarm_id = services["alarm_svc"].set_alarm(aid, FUTURE, message="wake")
            assert services["alarm_svc"].check_alarms(aid) == []  # still pending

            _jump_agent_clock(services)
            fresh = services["alarm_svc"].check_alarms(aid)
            assert [a["id"] for a in fresh] == [alarm_id]
            assert services["alarm_svc"].check_alarms(aid) == []  # fires only once
            assert services["alarm_svc"].get_pending_alarms(aid) == []
            assert [a["id"] for a in services["alarm_svc"].get_triggered_alarms(aid)] == [alarm_id]

            assert services["alarm_svc"].cancel_alarm(alarm_id, aid) is False
            assert services["alarm_svc"].acknowledge_alarm(alarm_id, aid) is True
            assert services["alarm_svc"].get_triggered_alarms(aid) == []
            assert services["alarm_svc"].list_alarms(aid) == []
        finally:
            stop_services(services)


def test_acknowledge_pending_alarm_same_state_both_paths() -> None:
    """The same acknowledge of a pending alarm leaves the same state on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"ackpending-{path}").agent_id
                alarm_id = services["alarm_svc"].set_alarm(aid, FUTURE, message="pending")
                if path == "sim":
                    dispatch(services, aid, {"command": "acknowledge_alarm", "alarm_id": alarm_id})
                else:
                    agent = services["agent_mgr"].get_agent(aid)
                    _runner(services)._handle_commands_in_order(
                        json.dumps({"command": "acknowledge_alarm", "alarm_id": alarm_id}),
                        agent, aid)
                # Alarm ids are crypto-random per set_alarm; normalize only
                # that field before comparing the recorded outcomes.
                outcomes = _assistant_payloads(services, aid)
                for outcome in outcomes:
                    if outcome.get("alarm_id") == alarm_id:
                        outcome["alarm_id"] = "<alarm_id>"
                observed[path] = (services["alarm_svc"].list_alarms(aid), outcomes)
            assert observed["sim"] == observed["run"]
            assert observed["run"][0] == []
        finally:
            stop_services(services)
