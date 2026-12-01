"""core/time alarm progression: a tick that loses the wake race (#301).

``AlarmScheduler._tick`` selects due alarms, then marks them with a guarded
``scheduler_woken = 1`` UPDATE and skips the wake/log when ``rowcount == 0``.
The tick never touches the agent-facing ``triggered`` transition — that is
fired by a turn's ``check_alarms`` so the full ``[Alarm Ringing!]`` banner
survives. Here a service proxy fires the same alarm between SELECT and UPDATE,
the way a concurrent runner/observer turn would, and observes that the tick
still wakes exactly once (its own marker) without double-firing. A control
agent without the race wakes normally.

Observations are alarm ids, pending/triggered counts and agent status — never
log wording.
"""

from __future__ import annotations

import datetime as dt
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from core.time.scheduler import AlarmScheduler
from log_service import DbLogHandler


DUE_AFTER = 60  # agent seconds from the pinned anchor to the alarm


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


class _RaceSvc:
    """Proxy that fires the selected alarm before the scheduler's UPDATE."""

    def __init__(self, real, alarm_svc, agent_id: str):
        self._real = real
        self._alarm_svc = alarm_svc
        self._agent_id = agent_id

    def __getattr__(self, name):
        return getattr(self._real, name)

    def query(self, sql, params=None):
        rows = self._real.query(sql, params)
        if "FROM agent_alarms" in sql and "scheduler_woken = 0" in sql and rows:
            self._alarm_svc.check_alarms(self._agent_id)
        return rows


def _seed(services: dict, name: str) -> tuple[str, str, str]:
    """Pin the clock, create a due-but-unfired alarm and park the agent idle."""
    aid = services["agent_mgr"].create_agent(name=name).agent_id
    time_svc, alarms = services["time_svc"], services["alarm_svc"]
    anchor = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    time_svc.set_config(real_epoch=anchor.isoformat(),
                        agent_epoch=anchor.isoformat(), ratio=1.0)
    alarm_id = alarms.set_alarm(
        aid, (anchor + dt.timedelta(seconds=DUE_AFTER)).isoformat(),
        message="race-probe")
    assert alarm_id is not None
    services["agent_mgr"].update_agent(aid, status="idle")
    # Jump the agent clock past the due time without touching wall time.
    time_svc.set_config(
        agent_epoch=(anchor + dt.timedelta(seconds=DUE_AFTER + 30)).isoformat())
    assert alarms.count_pending_alarms(aid) == 1
    return aid, alarm_id, anchor.isoformat()


def _woken(services: dict, alarm_id: str) -> int:
    row = services["svc"].query_one(
        "SELECT scheduler_woken FROM agent_alarms WHERE id = ?", (alarm_id,))
    return int(row["scheduler_woken"]) if row else -1


def _observed(services: dict, aid: str, alarm_id: str) -> tuple:
    alarms = services["alarm_svc"]
    agent = services["agent_mgr"].get_agent(aid)
    return (
        [a["id"] for a in alarms.get_triggered_alarms(aid)],
        alarms.count_pending_alarms(aid),
        alarms.count_triggered_alarms(aid),
        getattr(agent, "status", None),
        _woken(services, alarm_id),
    )


def test_tick_that_loses_the_race_fires_once_and_does_not_wake() -> None:
    """A competing check claims the ring; the tick still wakes exactly once."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            aid, alarm_id, _ = _seed(services, "tick-race")
            scheduler = AlarmScheduler(
                svc=_RaceSvc(services["svc"], services["alarm_svc"], aid),
                time_svc=services["time_svc"],
                agent_mgr=services["agent_mgr"],
                interval=0.05,
            )
            scheduler._tick()
            # The competitor fired the ring (triggered); the tick claimed its
            # own wake marker and woke the idle agent exactly once.
            assert _observed(services, aid, alarm_id) == ([alarm_id], 0, 1, "active", 1)

            # A later tick cannot re-fire or re-wake from the stale row either.
            scheduler._tick()
            assert _observed(services, aid, alarm_id) == ([alarm_id], 0, 1, "active", 1)
        finally:
            stop_services(services)


def test_uncontended_tick_fires_and_wakes_the_idle_agent() -> None:
    """Control: the same due alarm fires and wakes when nothing races it."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            aid, alarm_id, _ = _seed(services, "tick-clean")
            scheduler = AlarmScheduler(
                svc=services["svc"], time_svc=services["time_svc"],
                agent_mgr=services["agent_mgr"], interval=0.05,
            )
            scheduler._tick()
            # No competitor: the tick wakes (marker set, agent active) but the
            # ring itself stays fresh until a turn's check_alarms fires it.
            assert _observed(services, aid, alarm_id) == ([], 1, 0, "active", 1)
        finally:
            stop_services(services)
