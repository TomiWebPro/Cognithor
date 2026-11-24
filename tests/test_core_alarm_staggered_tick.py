"""core/time alarm progression with several alarms due in the same tick.

The sibling progression smokes drive one due alarm at a time (plus owner
scoping and a scheduler wake). The remaining uncovered state contract is a
staggered set: one clock advance must fire every alarm that became due, leave
the still-future one pending, and stay idempotent on a repeat check. This is
the shape a human sees when an agent sets several alarms then advances time.

Observe state only — alarm ids in each view — never log or message wording.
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


def test_staggered_alarms_fire_by_due_time_and_idempotently() -> None:
    """One advance past two of three alarms fires exactly those two, once."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()  # drive the clock explicitly
            time_svc, alarms = services["time_svc"], services["alarm_svc"]
            # Pin both epochs so moving agent_epoch advances the clock by
            # seconds, not by decades (the default real_epoch is 1970).
            now = datetime.datetime.now(datetime.timezone.utc)
            time_svc.set_config(
                real_epoch=now.isoformat(), agent_epoch=now.isoformat(),
                ratio=1.0,
            )
            now = time_svc.now()

            soon = alarms.set_alarm(
                agent_id, (now + datetime.timedelta(seconds=1)).isoformat(),
                message="soon")
            later = alarms.set_alarm(
                agent_id, (now + datetime.timedelta(seconds=3)).isoformat(),
                message="later")
            much_later = alarms.set_alarm(
                agent_id, (now + datetime.timedelta(seconds=30)).isoformat(),
                message="much-later")
            assert soon and later and much_later

            # Before the clock advances nothing is due.
            assert alarms.check_alarms(agent_id) == []
            assert {a["id"] for a in alarms.get_pending_alarms(agent_id)} == {
                soon, later, much_later}

            # Move the agent clock to +5s: `soon` and `later` are due.
            time_svc.set_config(
                agent_epoch=(now + datetime.timedelta(seconds=5)).isoformat())
            fired = {a["id"] for a in alarms.check_alarms(agent_id)}
            assert fired == {soon, later}

            assert {a["id"] for a in alarms.get_triggered_alarms(agent_id)} == fired
            assert {a["id"] for a in alarms.get_pending_alarms(agent_id)} == {much_later}

            # A repeated check cannot fire the same alarms again.
            assert alarms.check_alarms(agent_id) == []
            assert {a["id"] for a in alarms.get_triggered_alarms(agent_id)} == fired

            # Acknowledging one leaves the other fired and the future pending.
            assert alarms.acknowledge_alarm(soon, agent_id) is True
            assert {a["id"] for a in alarms.get_triggered_alarms(agent_id)} == {later}
            assert {a["id"] for a in alarms.get_pending_alarms(agent_id)} == {much_later}
        finally:
            stop_services(services)
