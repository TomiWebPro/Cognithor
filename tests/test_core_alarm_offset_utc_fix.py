"""Offset-bearing alarm times fire at the right instant (#499).

Issue #499: ``set_alarm`` validated with ``fromisoformat`` (offset-aware) but
stored the raw string, while the due test is a TEXT compare against a
``+00:00`` now — so ``12:00+02:00`` (10:00 UTC) sorted after ``10:30+00:00``
and fired two hours late. Agent-time alarms are now persisted in UTC, so the
stored text orders by instant.
"""

from __future__ import annotations

import datetime
import tempfile
from pathlib import Path

from app_check import make_services, stop_services


def test_offset_alarm_stored_in_utc_and_fires_on_time() -> None:
    """A +02:00 alarm is stored as the same instant in +00:00."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            alarm_svc = services["alarm_svc"]
            now = alarm_svc._time_svc.now()
            assert now.tzinfo is not None
            # 1 hour in the future expressed with a +02:00 offset.
            future = now + datetime.timedelta(hours=1)
            offset = future.astimezone(
                datetime.timezone(datetime.timedelta(hours=2)))
            alarm_id = alarm_svc.set_alarm(aid, offset.isoformat(), message="offset-test")
            assert alarm_id is not None
            stored = alarm_svc._svc.query_one(
                "SELECT alarm_time FROM agent_alarms WHERE id = ?", (alarm_id,))
            assert stored["alarm_time"].endswith("+00:00"), stored
            # Same instant, and not yet due.
            assert (datetime.datetime.fromisoformat(stored["alarm_time"])
                    - offset).total_seconds() == 0
            assert alarm_svc.check_alarms(aid) == []
        finally:
            stop_services(services)


def test_naive_alarm_time_still_accepted() -> None:
    """Naive input keeps working (interpreted in agent-clock terms)."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            alarm_svc = services["alarm_svc"]
            now = alarm_svc._time_svc.now()
            future = (now + datetime.timedelta(hours=1)).replace(tzinfo=None)
            alarm_id = alarm_svc.set_alarm(aid, future.isoformat())
            assert alarm_id is not None
        finally:
            stop_services(services)
