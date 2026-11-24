"""Smoke: AppHandlerContext's authoritative alarm/clock delegates.

Sibling tab smokes exercise ``AppTabManager`` directly and the
``get_app_config``/``list_open_tabs`` accessors, but nothing drives the
alarm/clock half of ``AppHandlerContext`` (core/app/app_manager.py:316-372).
Apps such as ``reminder`` use these delegates instead of raw SQL against the
frozen alarm table, so a human driving the simulator must see the same world.

Observations are stored alarm rows / returned ids and counts, never banner or
log wording. The scheduler is stopped so firing is driven explicitly.
"""

from __future__ import annotations

import datetime
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from core.app.app_manager import AppHandlerContext
from log_service import DbLogHandler

ANCHOR = "2026-01-01T00:00:00+00:00"
FUTURE = "2099-01-01T00:00:00+00:00"
PAST_WINDOW = "2099-01-02T00:00:00+00:00"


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


def _context(services: dict) -> AppHandlerContext:
    return AppHandlerContext(agent_app_mgr=services["agent_app_mgr"],
                             app_tab_mgr=services["app_tab_mgr"])


def test_agent_now_reads_the_authoritative_clock() -> None:
    """The delegate sees the same TimeService config the core services use."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            ctx = _context(services)
            # Anchor real and agent epochs together so moving agent_epoch has a
            # predictable effect on agent_now (default epochs are 1970/1970).
            anchor_now = datetime.datetime.now(datetime.timezone.utc)
            services["time_svc"].set_config(
                real_epoch=anchor_now.isoformat(), agent_epoch=anchor_now.isoformat(),
                ratio=1.0,
            )
            before = ctx.agent_now()
            assert isinstance(before, datetime.datetime)

            shift = datetime.timedelta(hours=2)
            services["time_svc"].set_config(agent_epoch=(before + shift).isoformat())
            after = ctx.agent_now()
            assert abs((after - before) - shift) < datetime.timedelta(seconds=1)

            bare = AppHandlerContext()
            assert bare.agent_now() is None
        finally:
            stop_services(services)


def test_alarm_delegates_fire_bound_and_owner_scope_alarms() -> None:
    """set/list/pending/triggered/check/cancel all route through core services."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            ctx = _context(services)
            services["time_svc"].set_config(
                real_epoch=ANCHOR, agent_epoch=ANCHOR, ratio=1.0,
            )

            ids = [ctx.set_alarm(aid, FUTURE, message=f"m{i}") for i in range(3)]
            assert all(ids)
            assert {a["id"] for a in ctx.list_alarms(aid)} == set(ids)
            assert len(ctx.get_pending_alarms(aid)) == 3
            assert {a["id"] for a in ctx.get_pending_alarms(aid, limit=2)}.issubset(set(ids))
            assert len(ctx.get_pending_alarms(aid, limit=2)) == 2
            assert ctx.check_due_alarms(aid) == []  # still in the future

            # Move the agent clock past the alarms and fire them explicitly.
            services["time_svc"].set_config(agent_epoch=PAST_WINDOW)
            fired = {a["id"] for a in ctx.check_due_alarms(aid)}
            assert fired == set(ids)
            assert {a["id"] for a in ctx.get_triggered_alarms(aid)} == set(ids)
            assert ctx.get_pending_alarms(aid) == []

            foreign = services["agent_mgr"].create_agent(name="foreign").agent_id
            assert ctx.get_pending_alarms(foreign) == []
            assert ctx.get_triggered_alarms(foreign) == []

            # cancel_alarm only touches *pending* rows. Rewind the agent clock
            # and create a fresh future alarm so owner scoping is checked on a
            # cancellable row.
            services["time_svc"].set_config(agent_epoch=ANCHOR)
            cancel_id = ctx.set_alarm(aid, FUTURE, message="cancel-me")
            assert ctx.cancel_alarm(cancel_id, foreign) is False
            assert cancel_id in {a["id"] for a in ctx.list_alarms(aid)}
            assert ctx.cancel_alarm(cancel_id, aid) is True
            assert ctx.cancel_alarm(cancel_id, aid) is False
            assert cancel_id not in {a["id"] for a in ctx.list_alarms(aid)}
        finally:
            stop_services(services)


def test_alarm_delegates_are_safe_without_services_or_agent() -> None:
    """A bare context and an empty agent id return empty/None results."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            bare = AppHandlerContext()
            assert bare.set_alarm(aid, FUTURE) is None
            assert bare.list_alarms(aid) == []
            assert bare.get_pending_alarms(aid) == []
            assert bare.get_triggered_alarms(aid) == []
            assert bare.check_due_alarms(aid) == []
            assert bare.cancel_alarm("anything", aid) is False

            ctx = _context(services)
            assert ctx.list_alarms("") == []
            assert ctx.get_pending_alarms("") == []
            assert ctx.get_triggered_alarms("") == []
            assert ctx.check_due_alarms("") == []
            assert ctx.cancel_alarm("anything", "") is False
        finally:
            stop_services(services)
