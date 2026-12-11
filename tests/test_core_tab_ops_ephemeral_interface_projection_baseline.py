"""Regression tests for app-facing tab previews and live render projection (#323)."""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from core.app.app_manager import AppHandlerContext
from log_service import DbLogHandler

APP = "write_to_file"


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (shared harness artifact)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def _projection(services: dict, aid: str, tab_id: str, **options) -> dict:
    ctx = AppHandlerContext(
        agent_app_mgr=services["agent_app_mgr"], app_tab_mgr=services["app_tab_mgr"]
    )
    return next(t for t in ctx.list_open_tabs(aid, **options) if t["id"] == tab_id)


def test_persistent_tab_projects_its_stored_interface_control() -> None:
    """Control: a persistent tab's projected ``interface_text`` is non-empty."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, APP)
            tab_id, _ = services["app_tab_mgr"].open_app(
                agent_id=aid, app_id=APP, tab_label="PER", params={},
                is_persistent=True,
            )
            projected = _projection(services, aid, tab_id, include_interface=True)
            assert projected["is_persistent"] is True
            assert len(projected["interface_text"]) > 0
        finally:
            stop_services(services)


def test_ephemeral_projection_renders_without_persisting() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, APP)
            tab_id, _ = services["app_tab_mgr"].open_app(
                agent_id=aid, app_id=APP, tab_label="EPH", params={},
                is_persistent=False,
            )

            manager = services["app_tab_mgr"]
            assert manager.get_open_app(tab_id, agent_id=aid).interface_text is None
            rendered = manager.refresh_interface(tab_id, agent_id=aid)
            assert rendered

            projected = _projection(services, aid, tab_id, interface_preview_chars=20)
            assert projected["is_persistent"] is False
            assert projected["interface_chars"] == len(rendered)
            assert projected["interface_preview"] == rendered[:20]
            assert "interface_text" not in projected
            assert _projection(services, aid, tab_id, include_interface=True)["interface_text"] == rendered
            assert manager.get_open_app(tab_id, agent_id=aid).interface_text is None
        finally:
            stop_services(services)
