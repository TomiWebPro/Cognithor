"""core/context_window build smokes: stored tab text tracks finalized accounting.

``get_agent_context`` finalizes the ``__context_window__`` token count and
persists it (params + interface_text) exactly once so the displayed, stored and
returned figures agree (issues #017/#157). No existing test reads the CW tab's
stored ``interface_text`` at all — they only read its params. These smokes
observe that stored text carries the finalized comma-formatted count and that
it refreshes when the assembled world grows.

Observations are numeric fields and their presence in stored/returned text —
never the prose of the rendered interface.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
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


def _cw_tab(services: dict, aid: str):
    tabs = [t for t in services["app_tab_mgr"].list_open_apps(aid)
            if t.app_id == "__context_window__"]
    assert len(tabs) == 1
    return tabs[0]


def test_stored_cw_text_tracks_finalized_used_tokens() -> None:
    """The persisted CW text carries the same finalized count as its params."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            context = services["app_tab_mgr"].get_agent_context(
                aid, notes_manager=services.get("notes_manager"),
                show_context_window=True, context_window=512,
            )
            assert context
            cw = _cw_tab(services, aid)
            params = json.loads(cw.params)
            used = params["used_tokens"]
            maximum = params["max_tokens"]
            assert maximum == 512
            assert used > 0
            assert cw.interface_text
            # Comma-formatted figures are the structural link between the
            # finalized params and the stored/returned interface text.
            assert f"{used:,}" in cw.interface_text
            assert f"{maximum:,}" in cw.interface_text
            assert f"{used:,}" in context
            built = services["app_tab_mgr"].refresh_interface(cw.id, agent_id=aid)
            assert f"{used:,}" in built
        finally:
            stop_services(services)


def test_stored_cw_text_refreshes_after_world_grows() -> None:
    """A larger assembled world yields a larger finalized count in stored text."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            mgr.get_agent_context(
                aid, notes_manager=services.get("notes_manager"),
                show_context_window=True, context_window=4096,
            )
            first = _cw_tab(services, aid)
            used1 = json.loads(first.params)["used_tokens"]

            services["diary_svc"].append_diary(aid, "x" * 2000)

            mgr.get_agent_context(
                aid, notes_manager=services.get("notes_manager"),
                show_context_window=True, context_window=4096,
            )
            second = _cw_tab(services, aid)
            used2 = json.loads(second.params)["used_tokens"]
            assert used2 > used1
            assert f"{used2:,}" in second.interface_text
            assert second.interface_text != first.interface_text
        finally:
            stop_services(services)
