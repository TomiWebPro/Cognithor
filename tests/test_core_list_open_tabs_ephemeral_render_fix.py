"""ctx.list_open_tabs renders ephemeral tabs like the agent sees (#323).

Issue #323: ephemeral tabs store NULL interface text and render on demand,
but the sanctioned app read path returned the raw NULL — audit apps reported
``chars: 0`` for tabs the agent saw fully rendered. The accessor now renders
on read through the cache-only path (no DB write, #075 invariant kept).
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

from app_check import dispatch, install_app, make_services, result_of, stop_services
from core.app.app_manager import AppHandlerContext
from log_service import DbLogHandler


def _ctx_for(services):
    return AppHandlerContext(
        agent_app_mgr=services["agent_app_mgr"],
        app_tab_mgr=services["app_tab_mgr"],
    )


def test_ephemeral_tab_reports_rendered_text() -> None:
    """list_open_tabs returns the rendered interface, not an empty string."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            services, aid = make_services(Path(tmp))
            try:
                services["alarm_scheduler"].stop()
                install_app(services, aid, "list_directory")
                mgr = services["app_tab_mgr"]
                mgr.open_app(aid, "list_directory", tab_label="ephem",
                             params={"path": str(tmp)})
                # Issue #291: the full render is opt-in.
                rows = _ctx_for(services).list_open_tabs(aid, include_interface=True)
                row = next(r for r in rows if r["tab_label"] == "ephem")
                assert len(row["interface_text"]) > 100
                # #075 invariant: still NULL in durable storage.
                stored = mgr._svc.query_one(
                    "SELECT interface_text FROM agent_open_apps "
                    "WHERE agent_id = ? AND tab_label = ?",
                    (aid, "ephem"))
                assert stored["interface_text"] is None
            finally:
                stop_services(services)
    finally:
        root.handlers = saved


def test_context_audit_sees_nonzero_chars() -> None:
    """The audit's live-record chars match the rendered tab text."""
    from apps.context_audit.handler import _live_records

    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            services, aid = make_services(Path(tmp))
            try:
                services["alarm_scheduler"].stop()
                install_app(services, aid, "list_directory")
                services["app_tab_mgr"].open_app(
                    aid, "list_directory", tab_label="ephem",
                    params={"path": str(tmp)})
                recs = _live_records(_ctx_for(services), aid, 40)
                ephem = [r for r in recs if r.get("tab_label") == "ephem"]
                assert ephem and ephem[0]["chars"] > 100
            finally:
                stop_services(services)
    finally:
        root.handlers = saved
