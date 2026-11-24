"""core/time alarm progression with naive ISO timestamps.

The sibling progression smokes always supply an explicit ``+00:00`` offset, so
``AlarmService.set_alarm``'s naive-datetime branches are never entered. A model
very commonly emits ``2099-01-01T00:00:00`` with no offset; the service must
interpret that as UTC, store it unchanged, and let the clock advance fire it
exactly as an offset-bearing time does. The two dispatch paths both call this
service, so the same naive command must leave the same stored row on each.

Also covers the legacy unscoped (``agent_id=None``) destructive accessors,
which owner-scoped tests deliberately bypass.

Observations are state only — stored rows and fired ids, never wording.
"""

from __future__ import annotations

import datetime
import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

FUTURE_NAIVE = "2099-01-01T00:00:00"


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


def _rows(services: dict, agent_id: str) -> list[tuple]:
    return [
        (a["alarm_time"], a["time_type"], a["message"], a["triggered"])
        for a in services["alarm_svc"].list_alarms(agent_id)
    ]


def _pin_clock(time_svc, now: datetime.datetime, ratio: float = 1.0) -> None:
    time_svc.set_config(
        real_epoch=now.isoformat(), agent_epoch=now.isoformat(), ratio=ratio)


def test_naive_agent_time_stored_raw_and_fires_when_clock_advances() -> None:
    """A naive agent-clock time is accepted, kept raw, and fires on advance."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            time_svc, alarms = services["time_svc"], services["alarm_svc"]
            now = datetime.datetime.now(datetime.timezone.utc)
            _pin_clock(time_svc, now)

            target = (time_svc.now() + datetime.timedelta(seconds=1)).replace(
                tzinfo=None).isoformat()
            alarm_id = alarms.set_alarm(aid, target)
            assert alarm_id
            row = next(a for a in alarms.list_alarms(aid) if a["id"] == alarm_id)
            assert row["alarm_time"] == target  # naive value stored unchanged
            assert alarms.check_alarms(aid) == []  # not due yet

            time_svc.set_config(
                agent_epoch=(now + datetime.timedelta(seconds=2)).isoformat())
            assert [a["id"] for a in alarms.check_alarms(aid)] == [alarm_id]
            assert [a["id"] for a in alarms.get_triggered_alarms(aid)] == [alarm_id]
        finally:
            stop_services(services)


def test_naive_real_time_maps_through_ratio_and_fires() -> None:
    """A naive real-clock time is treated as UTC and scaled by the ratio."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            time_svc, alarms = services["time_svc"], services["alarm_svc"]
            real_now = datetime.datetime.now(datetime.timezone.utc)
            _pin_clock(time_svc, real_now, ratio=5.0)

            target = (real_now + datetime.timedelta(seconds=2)).replace(
                tzinfo=None).isoformat()
            alarm_id = alarms.set_alarm(aid, target, time_type="real")
            assert alarm_id
            stored = datetime.datetime.fromisoformat(
                next(a for a in alarms.list_alarms(aid) if a["id"] == alarm_id)["alarm_time"])
            offset = (stored - time_svc.now()).total_seconds()
            assert 7 <= offset <= 13  # ~2 real s x ratio 5
            assert alarms.check_alarms(aid) == []

            time_svc.set_config(
                real_epoch=(real_now - datetime.timedelta(seconds=3)).isoformat())
            assert [a["id"] for a in alarms.check_alarms(aid)] == [alarm_id]
        finally:
            stop_services(services)


@pytest.mark.parametrize("command", ["set_alarm"])
def test_naive_time_command_same_stored_row_on_both_paths(command: str) -> None:
    """A naive-time set_alarm command lands on the same row via sim and runner.

    Only unslashed names are in the frozen core's recognized set; slash-prefixed
    names are inert on both paths (asserted in test_core_parity.py).
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"naive-alarm-{path}").agent_id
                _drive(services, aid, path, {
                    "command": command, "time": FUTURE_NAIVE, "message": "m",
                })
                observed[path] = _rows(services, aid)
            assert observed["sim"] == observed["run"]
            assert observed["run"] == [(FUTURE_NAIVE, "agent", "m", False)]
        finally:
            stop_services(services)


def test_unscoped_acknowledge_and_cancel_delete_by_id() -> None:
    """The legacy agent_id=None accessors still find and delete by id alone."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            other = services["agent_mgr"].create_agent(name="naive-other").agent_id
            alarms = services["alarm_svc"]
            a_id = alarms.set_alarm(aid, FUTURE_NAIVE, message="a")
            b_id = alarms.set_alarm(other, FUTURE_NAIVE, message="b")

            assert alarms.acknowledge_alarm(a_id) is True  # no agent_id
            assert alarms.list_alarms(aid) == []
            assert [a["id"] for a in alarms.list_alarms(other)] == [b_id]

            assert alarms.cancel_alarm(b_id) is True  # no agent_id
            assert alarms.list_alarms(other) == []
            assert alarms.cancel_alarm("no-such-id") is False
        finally:
            stop_services(services)
