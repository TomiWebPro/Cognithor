"""core/time alarm + clock progression gaps beyond the lifecycle smokes.

Siblings cover pending->fired->ack, ratio mapping, owner-scoped cancel and the
scheduler's idle wake. These smokes close the remaining state branches: clock
config validation/persistence, alarm id/row contract, unscoped and triggered
cancellation, scheduler no-wake and no-agent-manager paths, and the small
execute()/ratio-view contracts of the time and context-window handlers.

Observe stored state and outcome shapes only — never the wording of a message.
"""

from __future__ import annotations

import datetime
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from core.context_window.handler import ContextWindowHandler
from core.time.scheduler import AlarmScheduler
from core.time.time_handler import TimeHandler
from core.time.time_service import TimeService
from log_service import DbLogHandler

FUTURE = "2099-01-01T00:00:00+00:00"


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


@pytest.mark.parametrize("ratio", [0, -1], ids=["zero", "negative"])
def test_time_config_rejects_nonpositive_ratio(ratio) -> None:
    """The agent clock refuses a ratio that would freeze or reverse time."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            with pytest.raises(ValueError):
                services["time_svc"].set_config(ratio=ratio)
        finally:
            stop_services(services)


def test_time_config_persists_across_service_instances() -> None:
    """A configured epoch/ratio is reloadable from the DB by a fresh service."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            time_svc = services["time_svc"]
            real = "2000-01-01T00:00:00+00:00"
            agent = "2020-01-01T00:00:00+00:00"
            configured = time_svc.set_config(
                real_epoch=real, agent_epoch=agent, ratio=3.0)

            reloaded = TimeService(services["svc"]).get_config()
            assert (reloaded.real_epoch, reloaded.agent_epoch, reloaded.ratio) == (
                configured.real_epoch, configured.agent_epoch, configured.ratio)
        finally:
            stop_services(services)


def test_alarm_id_has_expected_shape() -> None:
    """Alarm ids are 8-char lowercase alphanumeric (#145)."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            alarm_id = services["alarm_svc"].set_alarm(aid, FUTURE, message="m")
            assert alarm_id
            assert len(alarm_id) == 8
            assert alarm_id.isalnum() and alarm_id == alarm_id.lower()
        finally:
            stop_services(services)


def test_list_alarms_reports_fields_in_created_order() -> None:
    """list_alarms returns complete rows newest-first with a boolean trigger flag."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            alarm_svc = services["alarm_svc"]
            for msg in ("a", "b", "c"):
                assert alarm_svc.set_alarm(aid, FUTURE, message=msg)
            rows = alarm_svc.list_alarms(aid)

            assert len(rows) == 3
            for row in rows:
                assert {"id", "agent_id", "alarm_time", "time_type", "message",
                        "triggered", "created_at"} <= set(row)
                assert row["agent_id"] == aid
                assert isinstance(row["triggered"], bool)
                assert row["triggered"] is False
            assert [r["created_at"] for r in rows] == sorted(
                (r["created_at"] for r in rows), reverse=True)
        finally:
            stop_services(services)


def test_cancel_unscoped_pending_alarm_but_not_a_triggered_one() -> None:
    """Unscoped cancel deletes only a still-pending alarm (#145)."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            time_svc, alarm_svc = services["time_svc"], services["alarm_svc"]
            now = time_svc.now()
            fired = alarm_svc.set_alarm(
                aid, (now + datetime.timedelta(seconds=1)).isoformat(),
                message="fired")
            pending = alarm_svc.set_alarm(aid, FUTURE, message="pending")
            time_svc.set_config(
                agent_epoch=(now + datetime.timedelta(seconds=2)).isoformat())
            assert [a["id"] for a in alarm_svc.check_alarms(aid)] == [fired]

            assert alarm_svc.cancel_alarm(fired) is False
            assert alarm_svc.cancel_alarm(pending) is True
            assert [a["id"] for a in alarm_svc.list_alarms(aid)] == [fired]
        finally:
            stop_services(services)


@pytest.mark.parametrize("status", ["paused", "active"])
def test_scheduler_does_not_wake_non_idle_agents(status) -> None:
    """A due alarm fires but only an idle agent is transitioned to active."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            time_svc, alarm_svc, agent_mgr = (
                services["time_svc"], services["alarm_svc"], services["agent_mgr"])
            now = time_svc.now()
            alarm_id = alarm_svc.set_alarm(
                aid, (now + datetime.timedelta(seconds=1)).isoformat(),
                message="wake")
            agent_mgr.update_agent(aid, status=status)
            time_svc.set_config(
                agent_epoch=(now + datetime.timedelta(seconds=2)).isoformat())

            scheduler = AlarmScheduler(
                svc=services["svc"], time_svc=time_svc, agent_mgr=agent_mgr)
            scheduler._tick()

            # Issue #301: the tick wakes (marker only) without consuming the
            # ring; a non-idle agent keeps its status.
            row = services["svc"].query_one(
                "SELECT triggered, scheduler_woken FROM agent_alarms WHERE id = ?",
                (alarm_id,))
            assert row is not None and row["scheduler_woken"] == 1
            assert row["triggered"] == 0
            assert agent_mgr.get_agent(aid).status == status
        finally:
            stop_services(services)


def test_scheduler_tick_without_agent_manager_is_safe() -> None:
    """A scheduler with no agent_mgr still wakes alarms without waking anything."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            time_svc, alarm_svc = services["time_svc"], services["alarm_svc"]
            now = time_svc.now()
            alarm_id = alarm_svc.set_alarm(
                aid, (now + datetime.timedelta(seconds=1)).isoformat())
            time_svc.set_config(
                agent_epoch=(now + datetime.timedelta(seconds=2)).isoformat())

            scheduler = AlarmScheduler(svc=services["svc"], time_svc=time_svc)
            scheduler._tick()

            # Issue #301: the ring stays pending; only the wake marker is set.
            row = services["svc"].query_one(
                "SELECT triggered, scheduler_woken FROM agent_alarms WHERE id = ?",
                (alarm_id,))
            assert row is not None and row["scheduler_woken"] == 1
            assert row["triggered"] == 0
        finally:
            stop_services(services)


def test_time_handler_execute_and_ratio_views() -> None:
    """The time handler reports success and renders distinct ratio views."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            time_svc = services["time_svc"]
            handler = TimeHandler(time_svc)
            assert handler.execute({}) == {"success": True, "type": "system_time"}

            time_svc.set_config(ratio=5.0)
            faster = handler.generate_interface({"agent_id": "x"})
            time_svc.set_config(ratio=0.2)
            slower = handler.generate_interface({"agent_id": "x"})
            assert faster and slower and faster != slower
        finally:
            stop_services(services)


def test_context_window_handler_execute_success() -> None:
    """The context-window system tab reports a clean execute outcome."""
    assert ContextWindowHandler().execute({}) == {
        "success": True, "type": "system_context_window"}


def test_set_alarm_none_message_stores_empty_string() -> None:
    """A missing/None message is stored as empty, not the literal None."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            alarm_svc = services["alarm_svc"]
            alarm_id = alarm_svc.set_alarm(aid, FUTURE, message=None)
            row = next(a for a in alarm_svc.list_alarms(aid) if a["id"] == alarm_id)
            assert row["message"] == ""
        finally:
            stop_services(services)
