"""Alarm progression: AppHandlerContext.set_alarm forwards a non-default time_type.

``AppHandlerContext.set_alarm`` (core/app/app_manager.py:363-369) takes a
``time_type`` argument that defaults to ``"agent"``. Sibling handler-context
smokes only exercise the default, so a handler asking for a *real*-clock alarm
was never observed through the delegate. Apps must be able to schedule against
the authoritative clock without raw SQL against the frozen alarm table, so the
forwarded time_type must survive into the stored alarm row.

Observations are the stored rows' time_type and message — never banner wording.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from core.app.app_manager import AppHandlerContext
from log_service import DbLogHandler

ANCHOR = "2026-01-01T00:00:00+00:00"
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


def test_set_alarm_delegate_forwards_a_nondefault_time_type() -> None:
    """A real-time request stores a `real` row; the default still stores `agent`."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            ctx = AppHandlerContext(agent_app_mgr=services["agent_app_mgr"],
                                    app_tab_mgr=services["app_tab_mgr"])
            services["time_svc"].set_config(
                real_epoch=ANCHOR, agent_epoch=ANCHOR, ratio=1.0)

            real_id = ctx.set_alarm(aid, FUTURE, message="real-m", time_type="real")
            agent_id = ctx.set_alarm(aid, FUTURE, message="agent-m")
            assert real_id and agent_id and real_id != agent_id

            rows = {a["id"]: (a["time_type"], a["message"])
                    for a in ctx.list_alarms(aid)}
            assert rows[real_id] == ("real", "real-m")
            assert rows[agent_id] == ("agent", "agent-m")
        finally:
            stop_services(services)
