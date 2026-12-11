"""Time/context residue: notification guards, config validation and CW render.

Sibling files cover the ordinary alarm progression and context-window build
loops. This one pins the untested edges around them: a missing alarm service,
a fired alarm with no message, a dangling-agent alarm tick, malformed stored
time config, a non-numeric ratio, a negative context-window cap, and a context
build with no context-window handler registered.

Only returned strings' structural markers, stored ratio/alarm state and
exception types are observed — never notification wording.
"""

from __future__ import annotations

import datetime
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from core.context_window.handler import ContextWindowHandler
from core.time.alarm_service import build_alarm_notification, collect_alarm_notification
from core.time.scheduler import AlarmScheduler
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


def test_collect_alarm_notification_without_service_is_empty() -> None:
    """A dispatch without an alarm service gets no banner and no DB access."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            assert collect_alarm_notification(None, agent_id) == ""
        finally:
            stop_services(services)


def test_fresh_alarm_notification_reports_id_without_message() -> None:
    """A freshly fired alarm with no message still exposes its id."""
    note = build_alarm_notification([{"id": "no-msg-1", "message": ""}], [])
    assert "no-msg-1" in note
    assert "None" not in note


def test_scheduler_tick_fires_dangling_agent_alarm() -> None:
    """A due alarm for a deleted agent fires without waking anything."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            now = services["time_svc"].now()
            past = (now - datetime.timedelta(seconds=60)).isoformat()
            # Seed a due row directly: set_alarm() rejects past times by design,
            # but a dangling row can outlive a deleted agent.
            services["svc"].execute(
                "INSERT INTO agent_alarms "
                "(id, agent_id, alarm_time, time_type, message, triggered) "
                "VALUES (?, ?, ?, ?, ?, 0)",
                ("dangling-1", "deleted-agent", past, "agent", "m"),
            )

            scheduler = AlarmScheduler(
                svc=services["svc"], time_svc=services["time_svc"],
                agent_mgr=services["agent_mgr"],
            )
            scheduler._tick()

            # Issue #301: the tick wakes the dangling row (marker only);
            # the ring stays pending and no agent is woken.
            rows = services["alarm_svc"].list_alarms("deleted-agent")
            assert len(rows) == 1
            assert rows[0]["triggered"] is False
            woken = services["svc"].query_one(
                "SELECT scheduler_woken FROM agent_alarms WHERE id = 'dangling-1'")
            assert woken is not None and woken["scheduler_woken"] == 1
        finally:
            stop_services(services)


def test_stored_bad_ratio_falls_back_on_time_service_reload() -> None:
    """A corrupt stored ratio leaves the reloaded clock usable."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["svc"].execute(
                "INSERT OR REPLACE INTO time_config (key, value) VALUES (?, ?)",
                ("ratio", "not-a-float"),
            )
            reloaded = TimeService(services["svc"])
            assert reloaded.get_ratio() == services["time_svc"].get_ratio()
            assert isinstance(reloaded.now(), datetime.datetime)
        finally:
            stop_services(services)


def test_set_config_rejects_non_numeric_ratio_without_persisting() -> None:
    """A string ratio is rejected before the stored config changes."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            time_svc = services["time_svc"]
            before = time_svc.get_config().ratio
            with pytest.raises(ValueError):
                time_svc.set_config(ratio="3")
            assert time_svc.get_config().ratio == before
        finally:
            stop_services(services)


def test_context_window_handler_negative_max_tokens_stays_bounded() -> None:
    """A negative cap takes the zero-percent branch instead of dividing."""
    iface = ContextWindowHandler().generate_interface(
        {"used_tokens": 10, "max_tokens": -1}
    )
    assert isinstance(iface, str) and iface
    assert "0.0%" in iface


def test_context_build_skips_cw_section_without_handler() -> None:
    """A rebuild with no CW handler still renders tabs but emits no CW section."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            ctx = services["app_tab_mgr"].get_agent_context(
                agent_id, show_context_window=True, context_window=4096,
            )
            assert "[Context Window]" in ctx

            del services["app_tab_mgr"]._handlers["__context_window__"]
            without = services["app_tab_mgr"].get_agent_context(
                agent_id, show_context_window=True, context_window=4096,
            )
            assert "[Context Window]" not in without
            assert without.strip()
        finally:
            stop_services(services)
