"""Regression tests for identity and full-record tab lookups (#432)."""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from core.app.app_manager import AppHandler

APP = "list_directory"


class _SizedHandler(AppHandler):
    """Interface body length is controlled by the tab's ``n`` param."""

    def generate_interface(self, params, tab_label=None) -> str:
        return "[BIG]\n" + "x" * int(params.get("n", 0))


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (harness artifact)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if type(h).__name__ != "DbLogHandler"]
    try:
        yield
    finally:
        root.handlers = saved


def test_identity_lookup_omits_body_and_full_lookup_returns_it() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            install_app(services, aid, APP)
            mgr.register_handler(APP, _SizedHandler())

            target, _ = mgr.open_app(
                aid, APP, tab_label="Target", params={"n": 20000}, is_persistent=True
            )
            mgr.open_app(
                aid, APP, tab_label="Other", params={"n": 10000}, is_persistent=True
            )
            mgr.open_app(
                aid, APP, tab_label="Third", params={"n": 5000}, is_persistent=True
            )
            # A context build materializes the stored render for persistent tabs.
            mgr.get_agent_context(aid)

            tabs = [r for r in mgr.list_open_apps(aid) if r.app_id == APP]
            assert len(tabs) == 3
            # list_open_apps really does materialize the full stored render.
            assert any(len(r.interface_text or "") >= 20000 for r in tabs)

            found = mgr._find_tab_by_app_and_label(aid, APP, "Target")
            assert found is not None
            assert found.id == target
            assert found.params is None
            assert found.interface_text is None

            full = mgr.find_open_tab(aid, APP, "Target")
            assert full is not None
            assert full.id == target
            assert "x" * 20000 in full.interface_text
            assert mgr.find_open_tab(aid, APP, "Missing") is None
            assert mgr._find_tab_by_app_and_label(aid, APP, "Missing") is None
        finally:
            stop_services(services)
