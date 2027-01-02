"""AlarmScheduler lifecycle smokes: thread state transitions + the daemon loop.

The alarm-progression siblings drive ``_tick()`` by hand; none observe the
scheduler as a background daemon. These two close that gap: start/is_running/
stop (including idempotent double-start) and a real ``_run()`` loop that fires a
due alarm and wakes an idle agent. Observations are state only (flags, triggered
ids, agent status), never log or message wording. The daemon writes the trigger
flag before the status wake, so the wake is polled to the same deadline instead
of asserted on the first observed trigger (which raced under load).
"""

from __future__ import annotations

import datetime
import logging
import tempfile
import threading
import time
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from core.time.scheduler import AlarmScheduler
from log_service import DbLogHandler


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


def test_scheduler_start_is_running_stop_transitions() -> None:
    """Lifecycle flags and the daemon thread track start/stop, idempotently."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        scheduler = None
        try:
            services["alarm_scheduler"].stop()  # ignore the auto-started daemon
            scheduler = AlarmScheduler(
                svc=services["svc"], time_svc=services["time_svc"], interval=0.05,
            )
            assert scheduler.is_running is False

            scheduler.start()
            first_thread = scheduler._thread
            assert scheduler.is_running is True
            assert first_thread is not None and first_thread.is_alive()

            scheduler.start()  # already running: must not spawn a second thread
            assert scheduler.is_running is True
            assert scheduler._thread is first_thread

            scheduler.stop()
            assert scheduler.is_running is False
            first_thread.join(timeout=1.0)
            assert not first_thread.is_alive()
        finally:
            if scheduler is not None:
                scheduler.stop()
            stop_services(services)


class _Clock:
    def now(self) -> datetime.datetime:
        return datetime.datetime(2027, 1, 1)


class _SlowDatabase:
    """Stands for a database that is being read while the scheduler stops."""

    def __init__(self, seconds: float) -> None:
        self.seconds = seconds
        self.reading = threading.Event()
        self.in_use = False

    def query(self, *_args) -> list:
        self.in_use = True
        self.reading.set()
        time.sleep(self.seconds)
        self.in_use = False
        return []


def test_stop_waits_for_a_check_that_is_under_way() -> None:
    """Nothing reads the database any more once ``stop()`` has returned."""
    database = _SlowDatabase(0.3)
    scheduler = AlarmScheduler(svc=database, time_svc=_Clock(), interval=0.01)
    scheduler.start()
    assert database.reading.wait(5)
    scheduler.stop()
    assert not database.in_use
    assert not scheduler._thread.is_alive()


def test_stop_does_not_sit_out_a_long_interval() -> None:
    database = _SlowDatabase(0)
    scheduler = AlarmScheduler(svc=database, time_svc=_Clock(), interval=60)
    scheduler.start()
    assert database.reading.wait(5)
    started = time.monotonic()
    scheduler.stop()
    assert time.monotonic() - started < 3
    assert not scheduler._thread.is_alive()
    scheduler.start()
    assert scheduler.is_running and scheduler._thread.is_alive()
    scheduler.stop()


def test_scheduler_daemon_loop_fires_due_alarm_and_wakes_idle_agent() -> None:
    """The running daemon ticks on its own, triggers a due alarm and wakes idle."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        scheduler = None
        try:
            services["alarm_scheduler"].stop()  # only our daemon should drive state
            time_svc, alarm_svc, agent_mgr = (
                services["time_svc"], services["alarm_svc"], services["agent_mgr"])
            now = time_svc.now()
            alarm_id = alarm_svc.set_alarm(
                agent_id, (now + datetime.timedelta(seconds=1)).isoformat(),
                message="wake",
            )
            agent_mgr.update_agent(agent_id, status="idle")
            time_svc.set_config(
                agent_epoch=(now + datetime.timedelta(seconds=2)).isoformat())

            scheduler = AlarmScheduler(
                svc=services["svc"], time_svc=time_svc,
                agent_mgr=agent_mgr, interval=0.05,
            )
            scheduler.start()

            # Issue #301: the daemon claims only its wake marker; the ring
            # itself stays fresh (pending) until a turn's check_alarms fires
            # it, so the full [Alarm Ringing!] banner survives.
            def _woken() -> bool:
                row = services["svc"].query_one(
                    "SELECT scheduler_woken FROM agent_alarms WHERE id = ?",
                    (alarm_id,))
                return bool(row and row["scheduler_woken"])

            status = agent_mgr.get_agent(agent_id).status
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                status = agent_mgr.get_agent(agent_id).status
                if _woken() and status == "active":
                    break
                time.sleep(0.02)

            assert _woken()
            assert status == "active"
            # The ring was not consumed: still pending, fired by the turn.
            assert alarm_id not in [
                a["id"] for a in alarm_svc.get_triggered_alarms(agent_id)]
            fired = [a["id"] for a in alarm_svc.check_alarms(agent_id)]
            assert alarm_id in fired
        finally:
            if scheduler is not None:
                scheduler.stop()
                if scheduler._thread is not None:
                    scheduler._thread.join(timeout=1.0)
            stop_services(services)
