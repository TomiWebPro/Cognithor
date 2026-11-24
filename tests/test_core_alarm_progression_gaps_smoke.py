"""Alarm progression gaps: ratio-driven firing and due-time ordering.

Sibling alarm smokes advance the clock by rewinding ``real_epoch`` at a fixed
ratio, and compare multi-alarm results as unordered sets. Two contracts had no
smoke: (1) raising the ratio is itself a legitimate advance that crosses a
pending alarm's due boundary, and (2) ``check_alarms`` / ``get_triggered_alarms``
return alarms in due-time order even when they were inserted out of order.

Observations are state only (alarm ids, counts, pending/triggered partitions) —
never banner wording or log text.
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


def _anchor(services: dict) -> datetime.datetime:
    anchor = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    services["time_svc"].set_config(
        real_epoch=anchor.isoformat(),
        agent_epoch=anchor.isoformat(),
        ratio=1.0,
    )
    return anchor


def _rewind(services: dict, anchor: datetime.datetime, seconds: float) -> None:
    """Move agent time ~`seconds` ahead by moving real_epoch backwards."""
    services["time_svc"].set_config(
        real_epoch=(anchor - datetime.timedelta(seconds=seconds)).isoformat()
    )


def test_ratio_bump_crosses_pending_alarm_due_boundary() -> None:
    """A ratio increase scales already-elapsed real time into agent time and fires."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()  # drive the boundary explicitly
            anchor = _anchor(services)
            due = (services["time_svc"].now() + datetime.timedelta(seconds=10)).isoformat()
            alarms = services["alarm_svc"]
            alarm_id = alarms.set_alarm(aid, due, message="ratio")

            # 2 real seconds at ratio 1 -> +2 agent seconds: still pending.
            _rewind(services, anchor, 2)
            assert alarms.check_alarms(aid) == []
            assert alarms.count_pending_alarms(aid) == 1

            # Same 2 real seconds at ratio 10 -> +20 agent seconds: now due.
            services["time_svc"].set_config(ratio=10.0)
            fired = [a["id"] for a in alarms.check_alarms(aid)]
            assert fired == [alarm_id]
            assert alarms.check_alarms(aid) == []  # idempotent second check
            assert alarms.count_pending_alarms(aid) == 0
            assert [a["id"] for a in alarms.get_triggered_alarms(aid)] == [alarm_id]
        finally:
            stop_services(services)


def test_due_alarms_fire_in_due_time_not_insertion_order() -> None:
    """``check_alarms`` and ``get_triggered_alarms`` order by alarm_time ASC."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            anchor = _anchor(services)
            base = services["time_svc"].now()
            alarms = services["alarm_svc"]

            # Deliberately insert out of due order: late, early, middle.
            late = alarms.set_alarm(
                aid, (base + datetime.timedelta(seconds=3)).isoformat(), message="late"
            )
            early = alarms.set_alarm(
                aid, (base + datetime.timedelta(seconds=1)).isoformat(), message="early"
            )
            middle = alarms.set_alarm(
                aid, (base + datetime.timedelta(seconds=2)).isoformat(), message="middle"
            )

            _rewind(services, anchor, 5)  # all three now due
            expected = [early, middle, late]
            assert [a["id"] for a in alarms.check_alarms(aid)] == expected
            assert [a["id"] for a in alarms.get_triggered_alarms(aid)] == expected
            assert alarms.check_alarms(aid) == []  # idempotent under ordered processing
        finally:
            stop_services(services)
