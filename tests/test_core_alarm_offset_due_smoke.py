"""Alarm progression: offset-aware due boundaries vs the stored ISO string.

Sibling alarm smokes pin the clock with ``+00:00`` targets, so the two clocks
in ``core/time/alarm_service.py`` can disagree unnoticed:

* ``set_alarm`` parses the target to a timezone-aware ``datetime`` and compares
  chronologically against ``time_svc.now()`` (alarm_service.py:51-68);
* ``check_alarms`` compares the **raw stored ISO string** against
  ``time_svc.now().isoformat()`` as TEXT (alarm_service.py:79-85), while
  ``set_alarm`` stores the target with its original offset (alarm_service.py:75).

This file pins the boundary between them. The chronological *rejection* in
``set_alarm`` is observed (it works for an offset target whose local clock text
sorts in the future but whose instant is already past). A second test records a
still-open product bug: a future instant written with a negative offset is
accepted, then fired immediately because its local text sorts before ``now``.
That assertion is ``xfail(strict=False)`` so a fix flips it to XPASS; it is
reported, not fixed, by this testing job.

Observations are stored rows / pending-triggered partitions — never banner
wording or log text.
"""

from __future__ import annotations

import logging
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from log_service import DbLogHandler

AGENT_NOW = "2024-01-01T00:00:00+00:00"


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


def _pin_clock(services: dict, agent_epoch: str = AGENT_NOW) -> None:
    """Hold agent time essentially constant at ``agent_epoch`` for the test."""
    real_now = datetime.now(timezone.utc).isoformat()
    services["time_svc"].set_config(
        real_epoch=real_now, agent_epoch=agent_epoch, ratio=1e-7)


@pytest.fixture
def pinned_services():
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        services["alarm_scheduler"].stop()  # drive boundaries explicitly
        _pin_clock(services)
        try:
            yield services, aid
        finally:
            stop_services(services)


def test_set_alarm_rejects_past_instant_with_future_sorting_offset(pinned_services) -> None:
    """Rejection is chronological: 2023-12-31T19:00Z is past even though its
    text (``2024-01-01T05:00:00+10:00``) sorts after the agent-now text.
    """
    services, aid = pinned_services
    alarms = services["alarm_svc"]
    alarm_id = alarms.set_alarm(aid, "2024-01-01T05:00:00+10:00")
    assert alarm_id is None
    assert alarms.list_alarms(aid) == []
    assert alarms.count_pending_alarms(aid) == 0


@pytest.mark.xfail(
    strict=False,
    reason="product bug: check_alarms compares stored ISO text, so a future "
           "instant with a negative offset fires immediately (alarm_service.py:79-85)",
)
def test_future_instant_with_negative_offset_stays_pending_until_due(pinned_services) -> None:
    """2023-12-31T20:00:00-05:00 is 2024-01-01T01:00Z — an hour in the future.

    ``set_alarm`` accepts it (chronological check), but ``check_alarms`` fires
    it on the spot because ``'2023-12-31T20...'`` sorts before the agent-now
    string ``'2024-01-01T00...'``.
    """
    services, aid = pinned_services
    alarms = services["alarm_svc"]
    alarm_id = alarms.set_alarm(aid, "2023-12-31T20:00:00-05:00")
    assert alarm_id is not None
    assert [a["id"] for a in alarms.get_pending_alarms(aid)] == [alarm_id]
    assert alarms.check_alarms(aid) == []  # still an hour out
    assert [a["id"] for a in alarms.get_pending_alarms(aid)] == [alarm_id]
