"""core/time alarm progression + core/context window-build residual smokes.

Both dispatch paths share ``collect_alarm_notification`` and the per-turn
``AppTabManager`` cache, so a state divergence here shows up for a human in the
rebuilt window. Sibling files pin the single-alarm and single-boundary cases;
this file observes the unguarded combinations:

* two alarms firing together, and a non-idle agent being triggered but not woken;
* a fresh alarm alongside an already-triggered one in one notification;
* the bounded pending-alarm block inside an assembled window;
* that a newly-set alarm is visible in the very next rebuilt context — #217
  expires the interface cache per build, so no turn boundary is needed.

Assertions are on alarm rows, ids present in the window, and status flags —
never on the wording of a rendered interface. One observed product bug is
recorded as a non-strict xfail and reported; no product code is changed here.
"""

from __future__ import annotations

import datetime
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from core.time.alarm_service import build_alarm_notification
from core.time.scheduler import AlarmScheduler
from log_service import DbLogHandler

FRESH_MARKER = "FRESH-MARKER-ZEBRA"
PREV_MARKER = "PREV-MARKER-ZEBRA"
LIVE_MARKER = "LIVE-MARKER-ZEBRA"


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


def _triggered_ids(services: dict, agent_id: str) -> list[str]:
    return [a["id"] for a in services["alarm_svc"].get_triggered_alarms(agent_id)]


def test_due_alarms_all_transition_to_triggered_state() -> None:
    """Two simultaneously-due alarms both move to triggered state."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            time_svc = services["alarm_svc"]._time_svc
            now = time_svc.now()
            due = (now + datetime.timedelta(seconds=1)).isoformat()
            first = services["alarm_svc"].set_alarm(agent_id, due, message="one")
            second = services["alarm_svc"].set_alarm(agent_id, due, message="two")
            time_svc.set_config(
                agent_epoch=(now + datetime.timedelta(seconds=2)).isoformat())

            fired = [a["id"] for a in services["alarm_svc"].check_alarms(agent_id)]
            assert set(fired) == {first, second}
            assert set(_triggered_ids(services, agent_id)) == {first, second}
        finally:
            stop_services(services)


def test_scheduler_fires_alarm_but_keeps_non_idle_status() -> None:
    """A due alarm is woken for a busy agent without changing its status.

    Issue #301: the tick claims only its wake marker — the ring stays fresh
    (pending) until a turn's check_alarms fires it.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        scheduler = None
        try:
            services["alarm_scheduler"].stop()
            time_svc, alarm_svc, agent_mgr = (
                services["time_svc"], services["alarm_svc"], services["agent_mgr"])
            now = time_svc.now()
            alarm_id = alarm_svc.set_alarm(
                agent_id, (now + datetime.timedelta(seconds=1)).isoformat(),
                message="busy-agent",
            )
            agent_mgr.update_agent(agent_id, status="busy")
            time_svc.set_config(
                agent_epoch=(now + datetime.timedelta(seconds=2)).isoformat())

            scheduler = AlarmScheduler(
                svc=services["svc"], time_svc=time_svc, agent_mgr=agent_mgr)
            scheduler._tick()

            row = services["svc"].query_one(
                "SELECT scheduler_woken FROM agent_alarms WHERE id = ?", (alarm_id,))
            assert row is not None and row["scheduler_woken"] == 1
            assert alarm_id not in _triggered_ids(services, agent_id)
            assert agent_mgr.get_agent(agent_id).status == "busy"
            # The turn still fires the full ring afterwards.
            assert alarm_id in [
                a["id"] for a in services["alarm_svc"].check_alarms(agent_id)]
        finally:
            if scheduler is not None:
                scheduler.stop()
            stop_services(services)


@pytest.mark.xfail(
    strict=True,
    reason=("core/time/alarm_service.py:32-39 returns the fresh banner early, so "
            "previously-triggered-but-unacknowledged alarms vanish from the "
            "notification whenever any fresh alarm fires in the same turn"),
)
def test_previous_alarm_ids_survive_a_fresh_alarm_in_one_notification() -> None:
    """A mixed fresh + previously-triggered turn should show both alarm ids."""
    notification = build_alarm_notification(
        [{"id": FRESH_MARKER, "message": "fresh"}],
        [{"id": PREV_MARKER, "message": "previous"}],
    )
    assert FRESH_MARKER in notification
    assert PREV_MARKER in notification  # currently dropped -> known bug


def test_pending_alarm_block_is_bounded_in_assembled_context() -> None:
    """A dozen pending alarms show only the capped prefix in the window."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            now = services["time_svc"].now()
            markers = []
            for i in range(1, 13):
                marker = f"PENDING-MARKER-{i:02d}"
                markers.append(marker)
                services["alarm_svc"].set_alarm(
                    agent_id,
                    (now + datetime.timedelta(seconds=i)).isoformat(),
                    message=marker,
                )

            ctx = services["app_tab_mgr"].get_agent_context(
                agent_id, notes_manager=services["notes_manager"])
            visible = [m for m in markers if m in ctx]
            assert visible == markers[:10]
            assert len(visible) == 10
            assert services["alarm_svc"].count_pending_alarms(agent_id) == 12
        finally:
            stop_services(services)


def test_new_alarm_visible_in_next_rebuilt_context() -> None:
    """A newly-set alarm enters the window at the next build, without a turn boundary.

    #217 made the interface cache valid for one context build instead of a
    whole turn, so an alarm set after a warm build must already be visible in
    the next rebuild; advance_turn no longer gates that observation.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            mgr = services["app_tab_mgr"]
            mgr.get_agent_context(agent_id, notes_manager=services["notes_manager"])

            now = services["time_svc"].now()
            services["alarm_svc"].set_alarm(
                agent_id,
                (now + datetime.timedelta(hours=1)).isoformat(),
                message=LIVE_MARKER,
            )
            mid = mgr.get_agent_context(
                agent_id, notes_manager=services["notes_manager"])
            assert LIVE_MARKER in mid

            mgr.advance_turn(agent_id, notes_manager=services["notes_manager"])
            after = mgr.get_agent_context(
                agent_id, notes_manager=services["notes_manager"])
            assert LIVE_MARKER in after
        finally:
            stop_services(services)
