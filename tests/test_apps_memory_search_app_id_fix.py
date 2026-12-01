"""Displayed app ids are searchable in memory_search (#423).

Issue #423: a past action's app id was rendered in the label (``HARNESS
[fetch_url]``) but never included in the searchable text, so ``memory_search``
for that exact string returned zero matches. The searchable text now carries
the app id alongside summary and content.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

from app_check import make_services, stop_services
from log_service import DbLogHandler


def test_app_id_in_past_action_is_searchable() -> None:
    """A query for a displayed app id matches its past-action row."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            services, aid = make_services(Path(tmp))
            try:
                services["alarm_scheduler"].stop()
                services["past_actions_svc"].record_action(
                    aid, "assistant", '{"ok": true}',
                    app_id="fetch_url", time_svc=services["time_svc"],
                )
                from apps.memory_search.handler import search_memory
                from core.app.app_manager import AppHandlerContext

                ctx = AppHandlerContext(
                    agent_app_mgr=services["agent_app_mgr"],
                    app_tab_mgr=services["app_tab_mgr"],
                )
                out = search_memory(ctx, aid, "fetch_url", ["past_actions"], 10, 200)
                assert out["success"] is True
                assert out["match_count"] == 1
                assert out["matches"][0]["label"] == "ASSISTANT [fetch_url]"
            finally:
                stop_services(services)
    finally:
        root.handlers = saved
