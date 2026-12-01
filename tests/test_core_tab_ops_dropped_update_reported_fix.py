"""Dropped `_update_tabs` are reported, not silent (#507).

Issue #507: ``process_tab_operations`` silently skipped updates whose target
tab was not open while the app still reported success. The funnel now counts
those drops and both dispatch paths stamp the count into the in-turn result
(``_dropped_tab_updates``), which the past-action compactor preserves — the
cause survives in ``__past_actions__``.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, result_of, stop_services
from apps._lib.output import compact_for_past_action
from core.app.app_manager import AppTabManager
from log_service import DbLogHandler

APP = "list_directory"


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def test_zero_match_update_is_counted_and_returned() -> None:
    """The funnel returns the drop count instead of swallowing it."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            mgr: AppTabManager = services["app_tab_mgr"]
            dropped, _ = mgr.process_tab_operations(
                {"_update_tabs": [{
                    "app_id": APP, "tab_label": "never-opened", "params": {},
                }]},
                aid,
            )
            assert dropped == 1
        finally:
            stop_services(services)


def test_matched_update_reports_zero_drops() -> None:
    """A normal update keeps the zero-drop contract."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            mgr: AppTabManager = services["app_tab_mgr"]
            mgr.open_app(aid, APP, tab_label="here", params={"path": tmp})
            dropped, _ = mgr.process_tab_operations(
                {"_update_tabs": [{
                    "app_id": APP, "tab_label": "here", "params": {"marker": 1},
                }]},
                aid,
            )
            assert dropped == 0
        finally:
            stop_services(services)


def test_simulator_stamps_drop_count_into_execute_result() -> None:
    """The human-visible execute result carries the drop count."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            mgr: AppTabManager = services["app_tab_mgr"]
            tab_id, _ = mgr.open_app(aid, APP, tab_label="gone", params={"path": tmp})
            assert mgr.close_tab(tab_id, agent_id=aid)
            executed = result_of(dispatch(services, aid, {
                "command": "execute", "app_id": APP, "tab_label": "gone",
                "action": {"path": tmp},
            }), "execute")
            assert executed["success"] is True
            assert executed.get("_dropped_tab_updates") == 1
        finally:
            stop_services(services)


def test_compact_preserves_drop_count_for_past_actions() -> None:
    """The past-action compactor keeps the cause line's key field."""
    compact = compact_for_past_action(
        {"success": True, "app_id": APP, "_dropped_tab_updates": 2})
    assert compact["_dropped_tab_updates"] == 2
