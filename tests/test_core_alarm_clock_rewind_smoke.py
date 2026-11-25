"""core/time alarm progression: a rewound agent clock does not re-fire.

Siblings pin the pending -> triggered transition when the agent clock moves
*forward*. A human can also rewind the simulated clock (``set_config`` accepts
any agent epoch): a fired alarm must stay triggered exactly once, and a fresh
alarm set after the rewind must fire on its own due time. This smoke observes
that sticky trigger state across a forward jump, a rewind and a second jump,
with real and agent epochs pinned together so each jump is the only movement.

Observations are counts, ids and flags we set — never the wording of the
ringing banner or an error message.
"""

from __future__ import annotations

import datetime as dt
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


def _pin_epochs(time_svc) -> dt.datetime:
    """Coincide real and agent epochs so agent time starts at wall-clock now."""
    now = dt.datetime.now(dt.timezone.utc)
    time_svc.set_config(
        real_epoch=now.isoformat(), agent_epoch=now.isoformat(), ratio=1.0)
    return time_svc.now()


def _set_agent_epoch(time_svc, moment: dt.datetime) -> None:
    time_svc.set_config(agent_epoch=moment.isoformat())


def test_rewind_does_not_refire_a_triggered_alarm() -> None:
    """A fired alarm stays triggered when the agent clock is moved backwards."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            time_svc, alarms = services["time_svc"], services["alarm_svc"]
            start = _pin_epochs(time_svc)

            alarm_id = alarms.set_alarm(
                aid, (start + dt.timedelta(seconds=2)).isoformat(),
                message="once")
            assert alarm_id is not None
            assert alarms.count_pending_alarms(aid) == 1

            _set_agent_epoch(time_svc, start + dt.timedelta(seconds=5))
            assert [a["id"] for a in alarms.check_alarms(aid)] == [alarm_id]
            assert alarms.check_alarms(aid) == []

            _set_agent_epoch(time_svc, start - dt.timedelta(seconds=5))
            assert alarms.check_alarms(aid) == []
            assert alarms.count_pending_alarms(aid) == 0
            assert alarms.count_triggered_alarms(aid) == 1
            assert alarms.get_triggered_alarm_ids(aid, limit=3) == [alarm_id]
        finally:
            stop_services(services)


def test_new_alarms_after_rewind_fire_on_their_own_due_times() -> None:
    """A rewind does not break alarm setup for alarms set after it."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            time_svc, alarms = services["time_svc"], services["alarm_svc"]
            start = _pin_epochs(time_svc)

            _set_agent_epoch(time_svc, start - dt.timedelta(seconds=10))
            rewound = time_svc.now()

            first = alarms.set_alarm(
                aid, (rewound + dt.timedelta(seconds=2)).isoformat(),
                message="first")
            second = alarms.set_alarm(
                aid, (rewound + dt.timedelta(seconds=6)).isoformat(),
                message="second")
            assert first is not None and second is not None
            assert alarms.count_pending_alarms(aid) == 2
            assert alarms.check_alarms(aid) == []

            _set_agent_epoch(time_svc, rewound + dt.timedelta(seconds=4))
            assert [a["id"] for a in alarms.check_alarms(aid)] == [first]
            assert alarms.count_pending_alarms(aid) == 1

            _set_agent_epoch(time_svc, rewound + dt.timedelta(seconds=8))
            assert [a["id"] for a in alarms.check_alarms(aid)] == [second]
            assert alarms.count_pending_alarms(aid) == 0
            assert alarms.count_triggered_alarms(aid) == 2
        finally:
            stop_services(services)
