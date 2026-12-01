"""Smoke: remaining alarm-progression branches.

Sibling alarm smokes cover ratio bumps, due-time ordering of `check_alarms`,
the pending lifecycle and the scheduler daemon loop. This file pins four
branches they leave open: a *bounded* pending fetch selecting the earliest-due
alarms, None-message normalization in the fired views, the scheduler's own
rowcount guard under a repeated manual tick, and the time tab's pending block
guards.

Observations are alarm ids, counts, messages and agent status — never banner
or log wording.
"""

from __future__ import annotations

import datetime
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from core.time.scheduler import AlarmScheduler
from core.time.time_handler import TimeHandler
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


def test_bounded_pending_fetch_returns_earliest_due_first() -> None:
    """get_pending_alarms(limit=N) returns the N earliest-due alarms in order."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            alarms = services["alarm_svc"]
            base = services["time_svc"].now()
            # Insert out of due order: late, early, middle.
            late = alarms.set_alarm(aid, (base + datetime.timedelta(seconds=3)).isoformat())
            early = alarms.set_alarm(aid, (base + datetime.timedelta(seconds=1)).isoformat())
            middle = alarms.set_alarm(aid, (base + datetime.timedelta(seconds=2)).isoformat())

            bounded = alarms.get_pending_alarms(aid, limit=2)
            unbounded = alarms.get_pending_alarms(aid)

            assert [a["id"] for a in bounded] == [early, middle]
            assert [a["id"] for a in unbounded] == [early, middle, late]
            assert len(bounded) < len(unbounded)
        finally:
            stop_services(services)


def test_none_message_normalized_in_fired_views() -> None:
    """A None alarm message is reported as an empty string in both fired views."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            time_svc, alarms = services["time_svc"], services["alarm_svc"]
            now = time_svc.now()
            alarm_id = alarms.set_alarm(
                aid, (now + datetime.timedelta(seconds=1)).isoformat(), message=None,
            )
            time_svc.set_config(
                agent_epoch=(now + datetime.timedelta(seconds=2)).isoformat()
            )

            fired = alarms.check_alarms(aid)
            triggered = alarms.get_triggered_alarms(aid)

            assert [a["id"] for a in fired] == [alarm_id]
            assert [a["id"] for a in triggered] == [alarm_id]
            assert fired[0]["message"] == ""
            assert triggered[0]["message"] == ""
        finally:
            stop_services(services)


def test_repeated_manual_tick_fires_once_and_wakes_idle_agent() -> None:
    """The scheduler's rowcount guard makes a repeated tick idempotent."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        scheduler = None
        try:
            services["alarm_scheduler"].stop()
            time_svc, alarms, agent_mgr = (
                services["time_svc"], services["alarm_svc"], services["agent_mgr"])
            now = time_svc.now()
            alarm_id = alarms.set_alarm(
                aid, (now + datetime.timedelta(seconds=1)).isoformat(), message="tick",
            )
            agent_mgr.update_agent(aid, status="idle")
            time_svc.set_config(
                agent_epoch=(now + datetime.timedelta(seconds=2)).isoformat()
            )

            scheduler = AlarmScheduler(
                svc=services["svc"], time_svc=time_svc, agent_mgr=agent_mgr,
            )
            scheduler._tick()
            scheduler._tick()

            # Issue #301: repeated ticks stay idempotent on the wake marker;
            # the ring itself is still pending until the turn fires it.
            row = services["svc"].query_one(
                "SELECT triggered, scheduler_woken FROM agent_alarms WHERE id = ?",
                (alarm_id,))
            assert row is not None and row["scheduler_woken"] == 1
            assert row["triggered"] == 0
            assert alarms.count_pending_alarms(aid) == 1
            assert agent_mgr.get_agent(aid).status == "active"
            assert [a["id"] for a in alarms.check_alarms(aid)] == [alarm_id]
        finally:
            if scheduler is not None:
                scheduler.stop()
            stop_services(services)


def test_time_tab_pending_block_requires_both_service_and_agent_id() -> None:
    """The pending-alarm block appears only with an alarm service and an agent id."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            alarms = services["alarm_svc"]
            alarm_id = alarms.set_alarm(
                aid,
                (services["time_svc"].now() + datetime.timedelta(seconds=30)).isoformat(),
                message="visible",
            )
            time_svc = services["time_svc"]

            with_id = TimeHandler(time_svc, alarms).generate_interface({"agent_id": aid})
            no_agent = TimeHandler(time_svc, alarms).generate_interface({})
            no_service = TimeHandler(time_svc).generate_interface({"agent_id": aid})

            assert alarm_id in with_id
            assert alarm_id not in no_agent
            assert alarm_id not in no_service
        finally:
            stop_services(services)
