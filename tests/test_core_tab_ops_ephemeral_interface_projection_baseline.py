"""``ctx.list_open_tabs()`` reports a false world for ephemeral tabs (#323).

Issue #075 made ephemeral tabs store ``interface_text = NULL`` and render on
demand only during context assembly. The sanctioned app read path was never
updated: ``AppHandlerContext.list_open_tabs`` projects ``rec.interface_text or
""`` from a fresh ``list_open_apps()`` SELECT, so every ephemeral app tab looks
empty to apps even though the agent's rebuilt context shows its full text.
``context_audit`` then reports ``chars=0`` and ``stage_digest`` gets no preview.

Observations are structural (projected field emptiness, persistence flag,
non-empty render length), never rendered wording, ids or timestamps. Pinned as
a KNOWN BASELINE so a render-on-read accessor can flip the ephemeral assertion.
"""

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


def _projection(services: dict, aid: str, tab_id: str) -> dict:
    ctx = AppHandlerContext(
        agent_app_mgr=services["agent_app_mgr"], app_tab_mgr=services["app_tab_mgr"]
    )
    return next(t for t in ctx.list_open_tabs(aid) if t["id"] == tab_id)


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
            projected = _projection(services, aid, tab_id)
            assert projected["is_persistent"] is True
            assert len(projected["interface_text"]) > 0
        finally:
            stop_services(services)


def test_ephemeral_tab_projects_empty_interface_known_baseline() -> None:
    """KNOWN BASELINE (#323): an ephemeral tab looks empty even after rendering.

    The tab really has a non-empty rendered interface (``refresh_interface``),
    but the projection stays empty — an app reading the sanctioned accessor sees
    a different world than the agent's rebuilt context.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, APP)
            tab_id, _ = services["app_tab_mgr"].open_app(
                agent_id=aid, app_id=APP, tab_label="EPH", params={},
                is_persistent=False,
            )

            assert _projection(services, aid, tab_id)["is_persistent"] is False
            assert _projection(services, aid, tab_id)["interface_text"] == ""

            rendered = services["app_tab_mgr"].refresh_interface(tab_id, agent_id=aid)
            assert rendered and len(rendered) > 0
            # Render-only: the projection still reports an empty interface.
            assert _projection(services, aid, tab_id)["interface_text"] == ""
        finally:
            stop_services(services)
