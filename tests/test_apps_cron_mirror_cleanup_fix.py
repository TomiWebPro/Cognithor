"""Fired cron mirror alarms are cleaned up, not leaked (#328).

Issue #328: ``cron_job`` re-arm dropped the old mirror via ``cancel_alarm``,
which only matches pending rows — a mirror that already fired survived every
re-arm as a phantom ``[cron:<id>]`` row. The context now exposes
``acknowledge_alarm`` (delete by id) and the app falls back to it.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

from app_check import make_services, stop_services
from log_service import DbLogHandler


def _ctx(services):
    from core.app.app_manager import AppHandlerContext

    return AppHandlerContext(
        agent_app_mgr=services["agent_app_mgr"],
        app_tab_mgr=services["app_tab_mgr"],
    )


def test_fired_mirror_is_removed_on_rearm() -> None:
    """A triggered mirror does not survive the next check cycle."""
    import logging as _logging

    root = _logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            services, aid = make_services(Path(tmp))
            try:
                from apps.cron_job.handler import _drop_mirror_alarm

                ctx = _ctx(services)
                alarm_svc = services["alarm_svc"]
                now = alarm_svc._time_svc.now()
                import datetime

                past = (now - datetime.timedelta(seconds=5)).isoformat()
                alarm_id = alarm_svc._svc.execute(
                    "INSERT INTO agent_alarms (id, agent_id, alarm_time, message, triggered)"
                    " VALUES (?, ?, ?, ?, 0)",
                    ("mirror-1", aid, past, "[cron:job-1]"),
                ) and "mirror-1"
                # Fire it: the scheduler-equivalent flip to triggered = 1.
                fired = alarm_svc.check_alarms(aid)
                assert [a["id"] for a in fired] == ["mirror-1"]

                _drop_mirror_alarm(ctx, aid, {"alarm_id": "mirror-1"})
                remaining = alarm_svc._svc.query(
                    "SELECT id FROM agent_alarms WHERE agent_id = ?", (aid,))
                assert remaining == []
            finally:
                stop_services(services)
    finally:
        root.handlers = saved
