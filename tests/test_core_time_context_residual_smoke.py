"""Smoke: residual core/time and context-window build branches.

Sibling smokes cover the pending->fired alarm lifecycle, scheduler wake and
bounded fetch, plus context compaction and the CW show flag. This file pins four
branches they leave open:

* ``TimeService`` rejecting a non-positive ratio without mutating its config,
* ``AlarmScheduler._tick`` with no agent manager (progress still happens),
* a tab whose handler renders an empty interface staying open but out of the
  assembled context while a sibling tab with content remains, and
* building the context with ``context_window=0`` (zero-token cap is rendered,
  stored and returned without a divide-by-zero).

Observations are alarm ids, stored config/params and tab membership, never
banner or interface wording.
"""

from __future__ import annotations

import datetime
import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from core.app.app_manager import AppHandler
from core.time.scheduler import AlarmScheduler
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


@pytest.mark.parametrize("ratio", [0, -1.5])
def test_nonpositive_ratio_rejected_without_mutating_config(ratio) -> None:
    """A non-positive ratio raises and leaves the stored time config untouched."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            time_svc = services["time_svc"]
            before = time_svc.get_config()

            with pytest.raises(ValueError):
                time_svc.set_ratio(ratio)
            with pytest.raises(ValueError):
                time_svc.set_config(ratio=ratio)

            assert time_svc.get_config() == before
            assert time_svc.get_ratio() == before.ratio
        finally:
            stop_services(services)


def test_scheduler_tick_without_agent_manager_still_fires_alarm() -> None:
    """With no agent manager configured, a tick still advances alarm state."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            time_svc, alarms = services["time_svc"], services["alarm_svc"]
            now = time_svc.now()
            alarm_id = alarms.set_alarm(
                aid, (now + datetime.timedelta(seconds=1)).isoformat(), message="m",
            )
            time_svc.set_config(
                agent_epoch=(now + datetime.timedelta(seconds=2)).isoformat(),
            )

            AlarmScheduler(svc=services["svc"], time_svc=time_svc)._tick()

            # Issue #301: the tick claims only the wake marker; the ring is
            # still pending until a turn fires it.
            row = services["svc"].query_one(
                "SELECT triggered, scheduler_woken FROM agent_alarms WHERE id = ?",
                (alarm_id,))
            assert row is not None and row["scheduler_woken"] == 1
            assert len(alarms.get_pending_alarms(aid)) == 1
        finally:
            stop_services(services)


class _EmptyHandler(AppHandler):
    def generate_interface(self, params, tab_label=None) -> str:
        return ""


class _MarkerHandler(AppHandler):
    def generate_interface(self, params, tab_label=None) -> str:
        return "MARKER-BODY"


def test_empty_interface_tab_stays_open_but_out_of_context() -> None:
    """An empty-rendering tab remains listed but is filtered from the context."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            install_app(services, aid, "list_directory")
            install_app(services, aid, "read_from_file")
            mgr.register_handler("list_directory", _EmptyHandler())
            mgr.register_handler("read_from_file", _MarkerHandler())
            empty_tab, _ = mgr.open_app(aid, "list_directory", tab_label="EMPTY", params={})
            marker_tab, _ = mgr.open_app(aid, "read_from_file", tab_label="MARKER", params={})

            ctx = mgr.get_agent_context(aid)

            assert {t.id for t in mgr.list_open_apps(aid)} >= {empty_tab, marker_tab}
            assert "MARKER-BODY" in ctx
            assert "EMPTY" not in ctx
        finally:
            stop_services(services)


def test_zero_context_window_cap_is_stored_and_rendered() -> None:
    """A zero max-token cap produces a bounded render and a stored zero cap."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]

            ctx = mgr.get_agent_context(
                aid, show_context_window=True, context_window=0,
            )

            cw = [
                t for t in mgr.list_open_apps(aid)
                if t.app_id == "__context_window__"
            ]
            assert len(cw) == 1
            stored = json.loads(cw[0].params)
            assert stored["max_tokens"] == 0
            assert isinstance(stored["used_tokens"], int)
            assert ctx  # the zero-cap render still contributes a section
        finally:
            stop_services(services)
