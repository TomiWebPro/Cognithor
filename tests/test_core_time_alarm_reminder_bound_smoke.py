"""core/time alarm progression: fresh banner -> bounded unacknowledged reminder.

The alarm siblings pin the pending -> fired -> ack lifecycle and the full
``[Alarm Ringing!]`` banner. The other branch of the shared notification helper
is untested from the human dispatch path: once alarms have fired and no *new*
alarm rings on a later turn, the rebuilt context must show a single bounded
reminder naming only the first few ids instead of re-banner every fired alarm
on every turn (issue #076). This smoke observes that branch.

Observations are alarm ids, pending/triggered partitions and id presence in the
notification — never the banner's wording or log text.
"""

from __future__ import annotations

import datetime
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from core.time.alarm_service import collect_alarm_notification
from log_service import DbLogHandler

UTC = datetime.timezone.utc
N_ALARMS = 5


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


def _set_five_alarms(services: dict, agent_id: str) -> list[str]:
    """Set five staggered alarms through the human dispatch path."""
    now = services["time_svc"].now()
    ids = []
    for i in range(N_ALARMS):
        due = (now + datetime.timedelta(seconds=1 + i)).isoformat()
        result = dispatch(services, agent_id, {
            "command": "set_alarm", "time": due, "message": f"m{i}",
        })
        alarm = next(
            r["data"]["alarm_id"] for r in result
            if r.get("command") == "set_alarm" and r.get("type") == "result"
        )
        ids.append(alarm)
    return ids


def _context(services: dict, agent_id: str) -> str:
    return next(
        r["content"] for r in dispatch(services, agent_id, {"command": "context"})
        if r.get("type") == "context"
    )


def test_fresh_banner_then_bounded_repeated_reminder() -> None:
    """All five ids appear when they first fire, then only the first three on reads."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            anchor = datetime.datetime.now(UTC).replace(microsecond=0)
            services["time_svc"].set_config(
                real_epoch=anchor.isoformat(), agent_epoch=anchor.isoformat(), ratio=1.0)
            alarms = services["alarm_svc"]
            ids = _set_five_alarms(services, agent_id)
            assert alarms.count_pending_alarms(agent_id) == N_ALARMS
            assert not collect_alarm_notification(alarms, agent_id)

            # Advance past every due time; the context the human sees carries the
            # full set the first time they ring.
            services["time_svc"].set_config(
                agent_epoch=(anchor + datetime.timedelta(seconds=10)).isoformat())
            first_seen = _context(services, agent_id)
            triggered = [a["id"] for a in alarms.get_triggered_alarms(agent_id)]
            assert set(triggered) == set(ids)
            assert alarms.count_pending_alarms(agent_id) == 0
            assert all(alarm_id in first_seen for alarm_id in ids)

            # Subsequent turns must not re-banner them: only a bounded prefix of
            # ids is observable, and it is stable across repeated reads.
            seen = []
            for _ in range(2):
                reminder = collect_alarm_notification(alarms, agent_id)
                assert reminder
                seen.append([alarm_id for alarm_id in ids if alarm_id in reminder])
            assert seen[0] == seen[1] == ids[:3]
            assert all(alarm_id not in seen[0] for alarm_id in ids[3:])
        finally:
            stop_services(services)


def test_acknowledging_fired_alarms_shrinks_the_reminder() -> None:
    """Acknowledging fired alarms removes their ids from the rebuilt reminder."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            anchor = datetime.datetime.now(UTC).replace(microsecond=0)
            services["time_svc"].set_config(
                real_epoch=anchor.isoformat(), agent_epoch=anchor.isoformat(), ratio=1.0)
            alarms = services["alarm_svc"]
            ids = _set_five_alarms(services, agent_id)
            services["time_svc"].set_config(
                agent_epoch=(anchor + datetime.timedelta(seconds=10)).isoformat())
            _context(services, agent_id)

            for alarm_id in ids[:2]:
                acked = dispatch(services, agent_id, {
                    "command": "acknowledge_alarm", "alarm_id": alarm_id,
                })
                assert any(
                    r.get("command") == "acknowledge_alarm"
                    and r.get("data", {}).get("success") is True
                    for r in acked if r.get("type") == "result"
                )
            assert [a["id"] for a in alarms.get_triggered_alarms(agent_id)] == ids[2:]

            reminder = collect_alarm_notification(alarms, agent_id)
            assert [i for i in ids if i in reminder] == ids[2:]
        finally:
            stop_services(services)
