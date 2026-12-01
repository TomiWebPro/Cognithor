"""core/time alarm progression smokes beyond the pending/fired lifecycle loop.

test_core_time_context.py covers the basic agent-clock lifecycle and
test_core_alarm_observability.py covers what the simulator shows. This file
closes three uncovered branches of the same mechanism: real-time alarm mapping
through the agent clock ratio, the background scheduler's idle-agent wake, and
owner-scoped cancellation of a still-pending alarm.

Observations are state only (stored alarm rows, triggered ids, agent status),
never the wording of logs or messages.
"""

from __future__ import annotations

import datetime
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from core.time.scheduler import AlarmScheduler
from log_service import DbLogHandler

FUTURE = "2099-01-01T00:00:00+00:00"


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


def test_real_type_alarm_maps_ratio_and_fires() -> None:
    """A real-clock alarm is stored ~ratio*seconds out and fires when reached."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            # Stop the auto-started daemon so only explicit checks drive state.
            services["alarm_scheduler"].stop()
            time_svc, alarm_svc = services["time_svc"], services["alarm_svc"]
            real_now = datetime.datetime.now(datetime.timezone.utc)
            time_svc.set_config(
                real_epoch=real_now.isoformat(),
                agent_epoch=real_now.isoformat(), ratio=5.0,
            )

            target = (real_now + datetime.timedelta(seconds=2)).isoformat()
            alarm_id = alarm_svc.set_alarm(
                agent_id, target, time_type="real", message="m")
            assert alarm_id

            row = next(a for a in alarm_svc.list_alarms(agent_id) if a["id"] == alarm_id)
            stored = datetime.datetime.fromisoformat(row["alarm_time"])
            offset = (stored - time_svc.now()).total_seconds()
            assert 7 <= offset <= 11  # ~2 real s x ratio 5
            assert alarm_svc.check_alarms(agent_id) == []  # not due yet

            # Move the real epoch back 3 real seconds -> +15 agent seconds.
            time_svc.set_config(
                real_epoch=(real_now - datetime.timedelta(seconds=3)).isoformat())
            assert [a["id"] for a in alarm_svc.check_alarms(agent_id)] == [alarm_id]
        finally:
            stop_services(services)


def test_scheduler_tick_fires_and_wakes_idle_agent() -> None:
    """A due alarm is triggered by a scheduler tick and wakes an idle agent."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()  # drive ticks explicitly
            time_svc, alarm_svc = services["time_svc"], services["alarm_svc"]
            agent_mgr = services["agent_mgr"]
            now = time_svc.now()
            alarm_id = alarm_svc.set_alarm(
                agent_id, (now + datetime.timedelta(seconds=1)).isoformat(),
                message="wake",
            )
            agent_mgr.update_agent(agent_id, status="idle")

            # A deterministic, unstarted scheduler we drive by hand.
            scheduler = AlarmScheduler(
                svc=services["svc"], time_svc=time_svc, agent_mgr=agent_mgr)
            scheduler._tick()
            assert alarm_svc.get_triggered_alarms(agent_id) == []
            assert agent_mgr.get_agent(agent_id).status == "idle"

            # Advance the agent clock past the alarm and tick again.
            time_svc.set_config(
                agent_epoch=(now + datetime.timedelta(seconds=2)).isoformat())
            scheduler._tick()

            # Issue #301: the tick wakes but does not consume the ring.
            row = services["svc"].query_one(
                "SELECT triggered, scheduler_woken FROM agent_alarms WHERE id = ?",
                (alarm_id,))
            assert row is not None and row["scheduler_woken"] == 1
            assert row["triggered"] == 0
            assert agent_mgr.get_agent(agent_id).status == "active"
            assert [a["id"] for a in alarm_svc.check_alarms(agent_id)] == [alarm_id]
        finally:
            stop_services(services)


def test_cancel_alarm_is_owner_scoped() -> None:
    """An agent cannot cancel a pending alarm owned by another agent."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            other_id = services["agent_mgr"].create_agent(
                name="alarm-other-owner").agent_id
            alarm_svc = services["alarm_svc"]
            own = alarm_svc.set_alarm(agent_id, FUTURE, message="own")
            foreign = alarm_svc.set_alarm(other_id, FUTURE, message="foreign")

            assert alarm_svc.cancel_alarm(foreign, agent_id) is False
            assert [a["id"] for a in alarm_svc.list_alarms(other_id)] == [foreign]

            assert alarm_svc.cancel_alarm(foreign, other_id) is True
            assert alarm_svc.list_alarms(other_id) == []
            assert alarm_svc.cancel_alarm(own, agent_id) is True
            assert alarm_svc.list_alarms(agent_id) == []
        finally:
            stop_services(services)
