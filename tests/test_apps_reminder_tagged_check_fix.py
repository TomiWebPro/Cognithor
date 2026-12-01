"""Reminder check fires only its own alarms (#324).

Issue #324: ``reminder.check`` fired the agent-wide ``check_alarms``,
flipping ``triggered = 1`` for every due alarm of the agent while reporting
only ``[reminder]``-tagged ones — foreign alarms degraded to bare-id compact
reminders with no message and no acknowledge path. The app now uses the
tag-scoped firing delegate; untagged due alarms stay fresh.
"""

from __future__ import annotations

import datetime
import logging
import tempfile
from pathlib import Path

from app_check import make_services, stop_services
from log_service import DbLogHandler


def test_check_leaves_foreign_due_alarms_unfired() -> None:
    """A due bare alarm is still pending after reminder.check."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            services, aid = make_services(Path(tmp))
            try:
                from core.app.app_manager import AppHandlerContext

                ctx = AppHandlerContext(
                    agent_app_mgr=services["agent_app_mgr"],
                    app_tab_mgr=services["app_tab_mgr"],
                )
                from apps.reminder.handler import _check_reminders

                alarm_svc = services["alarm_svc"]
                now = alarm_svc._time_svc.now()
                past = (now - datetime.timedelta(seconds=5)).isoformat()
                # Insert directly: set_alarm rightly refuses past times, but
                # the firing path must handle rows that came due naturally.
                for i, message in (("rem-1", "[reminder] take out trash"),
                                   ("bare-1", "bare alarm for the agent")):
                    alarm_svc._svc.execute(
                        "INSERT INTO agent_alarms (id, agent_id, alarm_time, message, triggered)"
                        " VALUES (?, ?, ?, ?, 0)",
                        (i, aid, past, message),
                    )
                assert len(alarm_svc.get_pending_alarms(aid)) == 2

                out = _check_reminders(ctx, aid, 60, 10, now)
                assert out["success"] is True
                assert len(out["fired"]) == 1

                pending = [a["message"] for a in alarm_svc.get_pending_alarms(aid)]
                assert pending == ["bare alarm for the agent"]
                # The foreign alarm is still fresh for its own dispatch path.
                assert len(alarm_svc.check_alarms(aid)) == 1
            finally:
                stop_services(services)
    finally:
        root.handlers = saved
