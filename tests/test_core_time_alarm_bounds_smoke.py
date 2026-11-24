"""Smoke: untested bounds in alarm progression and the agent clock.

Sibling alarm/time smokes pin the pending→fired→ack lifecycle, scheduler wakeups
and the time-tab rendering. This file covers three adjacent boundaries:

* ``get_pending_alarms`` with zero, one and negative limits (the time tab's
  bounded fetch),
* ``TimeService`` falling back to its defaults when config rows are gone, and
* a ``real`` alarm whose target carries a non-UTC offset mapping onto the
  agent clock (the offset is significant, not normalized away).

Observations are stored rows/config and computed times, never rendered wording.
"""

from __future__ import annotations

import datetime
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from core.time.time_service import TimeService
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


def test_pending_alarm_limits_are_bounded_and_signed() -> None:
    """LIMIT 0 returns nothing; -1 means unbounded (SQLite semantics)."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            alarms = services["alarm_svc"]
            created = [
                alarms.set_alarm(aid, f"2099-01-0{i + 1}T00:00:00+00:00")
                for i in range(3)
            ]
            assert all(created)

            all_pending = alarms.get_pending_alarms(aid)
            assert [a["id"] for a in all_pending] == created
            assert alarms.get_pending_alarms(aid, limit=0) == []
            assert [a["id"] for a in alarms.get_pending_alarms(aid, limit=1)] == created[:1]
            assert [a["id"] for a in alarms.get_pending_alarms(aid, limit=-1)] == created
            assert alarms.count_pending_alarms(aid) == 3
        finally:
            stop_services(services)


def test_time_config_falls_back_to_defaults_when_rows_missing() -> None:
    """A fresh service rebuilds defaults if the config table rows are gone."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            svc = services["time_svc"]._svc
            services["time_svc"].set_config(ratio=7.0)
            assert services["time_svc"].get_config().ratio == 7.0

            svc.execute("DELETE FROM time_config")
            fresh = TimeService(svc)
            cfg = fresh.get_config()
            assert cfg.real_epoch == "1970-01-01T00:00:00+00:00"
            assert cfg.agent_epoch == "1970-01-01T00:00:00+00:00"
            assert cfg.ratio == 1.0
        finally:
            stop_services(services)


def test_real_alarm_with_non_utc_offset_maps_to_agent_clock() -> None:
    """A +10:00 target stays a real alarm and converts through the ratio."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            time_svc = services["time_svc"]
            time_svc.set_config(ratio=2.0)
            target_real = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=2)
            offset = datetime.timezone(datetime.timedelta(hours=10))
            target = target_real.astimezone(offset).isoformat()

            now_agent = time_svc.now()
            alarm_id = services["alarm_svc"].set_alarm(
                aid, target, time_type="real", message="offset"
            )
            assert alarm_id
            row = next(a for a in services["alarm_svc"].list_alarms(aid) if a["id"] == alarm_id)
            assert row["time_type"] == "real"

            expected = now_agent + datetime.timedelta(
                seconds=(target_real - datetime.datetime.now(datetime.timezone.utc)).total_seconds() * 2.0
            )
            stored = datetime.datetime.fromisoformat(row["alarm_time"])
            assert abs((stored - expected).total_seconds()) < 5
        finally:
            stop_services(services)
