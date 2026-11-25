"""core/time alarm progression: changing the ratio while an alarm is pending.

Siblings pin pending -> triggered when the agent clock is moved forward with a
fixed ratio. A human can also change the ratio mid-flight (``set_config`` accepts
any positive ratio): with the same real-time jump, a higher ratio reaches a
pending alarm's due time sooner, and an alarm that has fired must stay triggered
after a later ratio change. This smoke observes counts, ids and flags only —
never the wording of the ringing banner or an error.

Real and agent epochs are pinned together first, so shifting ``real_epoch``
backwards by a known amount is a deterministic stand-in for real time passing;
the resulting agent jump is about ``amount * ratio``. Wide margins (a 100 s due
time against 5 s / 15 s jumps) keep the few milliseconds of real time that
elapse during the test irrelevant to the assertions.
"""

from __future__ import annotations

import datetime as dt
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from log_service import DbLogHandler

DUE_AFTER = 100  # agent seconds from the pinned anchor to the alarm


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


def _pin(time_svc) -> dt.datetime:
    anchor = dt.datetime.now(dt.timezone.utc)
    time_svc.set_config(real_epoch=anchor.isoformat(),
                        agent_epoch=anchor.isoformat(), ratio=1.0)
    return anchor


def _shift_real(time_svc, anchor: dt.datetime, seconds: float) -> None:
    """Pretend ``seconds`` of real time passed since the pin."""
    time_svc.set_config(
        real_epoch=(anchor - dt.timedelta(seconds=seconds)).isoformat())


def test_higher_ratio_makes_a_pending_alarm_due_sooner() -> None:
    """With the same real jump, a 1x ratio stays pending while 10x fires."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            time_svc, alarms = services["time_svc"], services["alarm_svc"]
            anchor = _pin(time_svc)

            alarm_id = alarms.set_alarm(
                aid, (anchor + dt.timedelta(seconds=DUE_AFTER)).isoformat(),
                message="ratio-probe")
            assert alarm_id is not None
            assert alarms.check_alarms(aid) == []
            assert alarms.count_pending_alarms(aid) == 1

            # Ratio 1 with a 15 real s offset -> ~15 agent s, short of 100 s.
            _shift_real(time_svc, anchor, 15)
            assert alarms.check_alarms(aid) == []
            assert alarms.count_pending_alarms(aid) == 1

            # Same real offset, ratio 10 -> ~150 agent s: the alarm is now due.
            time_svc.set_config(ratio=10.0)
            fired = alarms.check_alarms(aid)
            assert [a["id"] for a in fired] == [alarm_id]
            assert alarms.count_pending_alarms(aid) == 0
            assert alarms.count_triggered_alarms(aid) == 1
        finally:
            stop_services(services)


def test_triggered_alarm_stays_triggered_after_ratio_change() -> None:
    """A lowered ratio after firing cannot re-arm or duplicate the alarm."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            time_svc, alarms = services["time_svc"], services["alarm_svc"]
            anchor = _pin(time_svc)

            alarm_id = alarms.set_alarm(
                aid, (anchor + dt.timedelta(seconds=DUE_AFTER)).isoformat(),
                message="once")
            assert alarm_id is not None

            time_svc.set_config(ratio=10.0)
            _shift_real(time_svc, anchor, 15)
            assert [a["id"] for a in alarms.check_alarms(aid)] == [alarm_id]

            # Reset the ratio and pass much more real time; no re-fire.
            time_svc.set_config(ratio=1.0)
            _shift_real(time_svc, anchor, 200)
            assert alarms.check_alarms(aid) == []
            assert alarms.count_pending_alarms(aid) == 0
            assert alarms.count_triggered_alarms(aid) == 1
            assert alarms.get_triggered_alarm_ids(aid, limit=3) == [alarm_id]
        finally:
            stop_services(services)
