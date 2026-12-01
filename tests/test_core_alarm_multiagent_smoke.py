"""Smoke: residual core/time alarm-progression branches.

Siblings cover single-agent due detection, ringing/ack lifecycle, staggered
firing, ratio conversions above 1 and bounded pending views. This file pins
three branches they leave open:

* one AlarmScheduler tick fires due alarms belonging to *different* agents,
* ``check_alarms`` returns the full structured row (owner, stored time, type)
   a human sees in the fired past action,
* a real-time alarm converts through a ratio *below* one (agent clock slower
   than human) and still fires once the simulated clock reaches it.

Observations are alarm ids, stored times and fired-row fields — never wording.
"""

from __future__ import annotations

import datetime
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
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


def _advance_to(time_svc, moment: datetime.datetime) -> None:
    time_svc.set_config(agent_epoch=moment.isoformat())


def test_single_tick_fires_due_alarms_for_multiple_agents() -> None:
    """The scheduler wakes due alarms across all agents, not just one owner.

    Issue #301: the tick claims only its wake marker across agents; each ring
    stays fresh until that agent's own turn fires it.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, first = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()  # only our manual tick drives state
            second = services["agent_mgr"].create_agent(name="alarm-second").agent_id
            now = services["time_svc"].now()
            target = (now + datetime.timedelta(seconds=1)).isoformat()
            alarm_svc = services["alarm_svc"]
            first_id = alarm_svc.set_alarm(first, target, message="one")
            second_id = alarm_svc.set_alarm(second, target, message="two")
            assert first_id and second_id

            _advance_to(services["time_svc"], now + datetime.timedelta(seconds=2))
            services["alarm_scheduler"]._tick()

            for aid, alarm_id in ((first, first_id), (second, second_id)):
                row = services["svc"].query_one(
                    "SELECT triggered, scheduler_woken FROM agent_alarms WHERE id = ?",
                    (alarm_id,))
                assert row is not None and row["scheduler_woken"] == 1
                assert row["triggered"] == 0
                # The agent's own turn still fires the full ring afterwards.
                assert alarm_id in {
                    a["id"] for a in alarm_svc.check_alarms(aid)}
        finally:
            stop_services(services)


def test_check_alarms_fired_rows_carry_owner_and_time_fields() -> None:
    """A fired row exposes the id, owner, stored time, time type and message."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            now = services["time_svc"].now()
            target = (now + datetime.timedelta(seconds=1)).isoformat()
            alarm_svc = services["alarm_svc"]
            alarm_id = alarm_svc.set_alarm(aid, target, message="shape")
            assert alarm_id
            _advance_to(services["time_svc"], now + datetime.timedelta(seconds=2))

            fired = alarm_svc.check_alarms(aid)

            assert len(fired) == 1
            row = fired[0]
            assert row["id"] == alarm_id
            assert row["agent_id"] == aid
            assert row["alarm_time"] == target
            assert row["time_type"] == "agent"
            assert row["message"] == "shape"
        finally:
            stop_services(services)


def test_real_alarm_converts_with_ratio_below_one() -> None:
    """A real-time alarm at ratio<1 maps to a shorter agent-time delay and fires."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            services["time_svc"].set_config(ratio=0.5)
            now = services["time_svc"].now()
            real_target = (
                datetime.datetime.now(datetime.timezone.utc)
                + datetime.timedelta(seconds=4)
            ).isoformat()
            alarm_svc = services["alarm_svc"]
            alarm_id = alarm_svc.set_alarm(
                aid, real_target, time_type="real", message="slow")
            assert alarm_id

            stored = [r for r in alarm_svc.list_alarms(aid) if r["id"] == alarm_id]
            assert len(stored) == 1
            delay = (datetime.datetime.fromisoformat(stored[0]["alarm_time"]) - now).total_seconds()
            assert 1.0 <= delay <= 4.0

            due = datetime.datetime.fromisoformat(stored[0]["alarm_time"])
            _advance_to(services["time_svc"], due + datetime.timedelta(seconds=1))
            assert alarm_id in {a["id"] for a in alarm_svc.check_alarms(aid)}
        finally:
            stop_services(services)
