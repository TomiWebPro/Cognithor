"""core/time bounded pending-alarm listing (issue #114) smoke.

The ``__time__`` tab is persistent, so every pending-alarm row and every message
char is paid on EVERY context rebuild. ``count_pending_alarms`` and
``get_pending_alarms(limit=...)`` were added to bound that cost, and the time
handler renders at most a small cap with a bounded message. No sibling test
drives those bounded accessors (``get_pending_alarms`` is only ever called
without a limit), so this file guards them directly.

Observations are state we set — exact counts, bounded row sets, and ids/markers
we injected — never the wording of the rendered interface.
"""

from __future__ import annotations

import datetime
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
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


def _setup(services: dict, aid: str):
    services["alarm_scheduler"].stop()  # only explicit checks drive state
    t, alarms = services["time_svc"], services["alarm_svc"]
    real_now = datetime.datetime.now(datetime.timezone.utc)
    t.set_config(real_epoch=real_now.isoformat(), agent_epoch=real_now.isoformat(), ratio=1.0)
    return t, alarms, t.now()


def test_count_pending_and_bounded_fetch_agree() -> None:
    """Exact count reports all pending rows; a limited fetch returns only the cap."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            _, alarms, now = _setup(services, aid)
            ids = [
                alarms.set_alarm(aid, (now + datetime.timedelta(seconds=100 + i)).isoformat(),
                                 message=f"m{i}")
                for i in range(12)
            ]
            assert all(ids)
            assert alarms.count_pending_alarms(aid) == 12
            assert len(alarms.get_pending_alarms(aid)) == 12

            limited = alarms.get_pending_alarms(aid, limit=3)
            assert len(limited) == 3
            assert {a["id"] for a in limited} <= set(ids)
        finally:
            stop_services(services)


def test_firing_an_alarm_removes_it_from_pending_count() -> None:
    """Once an alarm fires it no longer contributes to the pending count."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            t, alarms, now = _setup(services, aid)
            far = [
                alarms.set_alarm(aid, (now + datetime.timedelta(seconds=100 + i)).isoformat(),
                                 message="far")
                for i in range(4)
            ]
            near = alarms.set_alarm(
                aid, (now + datetime.timedelta(seconds=1)).isoformat(), message="near")
            assert alarms.count_pending_alarms(aid) == 5

            t.set_config(agent_epoch=(now + datetime.timedelta(seconds=2)).isoformat())
            assert [a["id"] for a in alarms.check_alarms(aid)] == [near]
            assert alarms.count_pending_alarms(aid) == 4
            assert {a["id"] for a in alarms.get_pending_alarms(aid)} == set(far)
        finally:
            stop_services(services)


def test_time_tab_renders_bounded_pending_rows_and_message() -> None:
    """The time tab renders at most the pending cap and caps a long message."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            t, alarms, now = _setup(services, aid)
            long_marker = "Z" * 200
            ids = [alarms.set_alarm(
                aid, (now + datetime.timedelta(seconds=100 + i)).isoformat(),
                message=long_marker if i == 0 else f"m{i}") for i in range(12)]
            assert all(ids)

            interface = TimeHandler(t, alarms).generate_interface({"agent_id": aid})
            rendered_ids = [alarm_id for alarm_id in ids if alarm_id in interface]
            assert len(rendered_ids) == 10  # _PENDING_ALARM_CAP
            assert long_marker not in interface  # _PENDING_MSG_CAP truncated it
            assert long_marker[:40] in interface
        finally:
            stop_services(services)
