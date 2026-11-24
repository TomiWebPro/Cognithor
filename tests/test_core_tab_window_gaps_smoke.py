"""Smoke: remaining AppTabManager tab-op and window-build branches.

Sibling smokes cover the open→execute→close loop, bulk close, scope and
budget exhaustion. This file pins five branches they leave open: an unknown
app id at the direct open choke point, the close affordance being ephemeral-
only, non-JSON-serializable params surviving storage, render-cache eviction on
a persistence change, and the context-window section toggle plus an exact
compaction accounting.

Observations are tab rows, stored params and counts — never rendered wording.
"""

from __future__ import annotations

import json
import logging
import re
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from core.app.app_manager import AppHandler
from log_service import DbLogHandler

APP = "list_directory"
BODY = "Z" * 300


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


class _ProbeHandler(AppHandler):
    """Deterministic multi-line interface so compaction has a body to hide."""

    def generate_interface(self, params, tab_label=None) -> str:
        return f"[FAT:{tab_label}]\n" + str(params.get("body", BODY))


def test_open_unknown_app_id_is_clean_value_error() -> None:
    """An app id absent from the registry is rejected at the single open choke point."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            with pytest.raises(ValueError):
                services["app_tab_mgr"].open_app(aid, "no_such_app_registered")
            assert services["app_tab_mgr"].list_open_apps(aid) == []
        finally:
            stop_services(services)


def test_close_affordance_only_on_ephemeral_tabs() -> None:
    """The rendered close shortcut is injected for ephemeral tabs only."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            mgr = services["app_tab_mgr"]
            mgr.register_handler(APP, _ProbeHandler())
            ephemeral, ephemeral_iface = mgr.open_app(aid, APP, tab_label="E", params={})
            persistent, persistent_iface = mgr.open_app(
                aid, APP, tab_label="P", params={}, is_persistent=True,
            )
            assert "close_tab" in ephemeral_iface
            assert str(ephemeral) in ephemeral_iface
            assert "close_tab" not in persistent_iface
            # The same split holds after a fresh render from the handler.
            assert "close_tab" in mgr.refresh_interface(ephemeral, agent_id=aid)
            assert "close_tab" not in mgr.refresh_interface(persistent, agent_id=aid)
        finally:
            stop_services(services)


def test_non_serializable_param_is_persisted_as_text() -> None:
    """A param the JSON encoder rejects is coerced to text, not dropped."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            mgr = services["app_tab_mgr"]
            marker = object()
            tab_id, _ = mgr.open_app(aid, APP, tab_label="P", params={"obj": marker})
            stored = json.loads(mgr.get_open_app(tab_id, agent_id=aid).params)
            assert stored["obj"] == str(marker)
            assert mgr.get_open_app(tab_id, agent_id=aid).agent_id == aid
        finally:
            stop_services(services)


def test_set_tab_persistence_invalidates_render_cache() -> None:
    """Changing a tab's persistence drops its cached render."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            mgr = services["app_tab_mgr"]
            mgr.register_handler(APP, _ProbeHandler())
            tab_id, _ = mgr.open_app(aid, APP, tab_label="C", params={})
            mgr.refresh_interface(tab_id, agent_id=aid)
            assert tab_id in mgr._interface_cache

            mgr.set_tab_persistence(tab_id, True, agent_id=aid)

            assert tab_id not in mgr._interface_cache
            assert mgr.get_open_app(tab_id, agent_id=aid).is_persistent is True
        finally:
            stop_services(services)


def test_context_window_section_follows_show_flag() -> None:
    """The CW tab is created/destroyed by the build flag and rendered accordingly."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            shown = mgr.get_agent_context(aid, show_context_window=True)
            assert any(
                r.app_id == "__context_window__" for r in mgr.list_open_apps(aid)
            )
            assert "[Context Window]" in shown

            hidden = mgr.get_agent_context(aid, show_context_window=False)
            assert not any(
                r.app_id == "__context_window__" for r in mgr.list_open_apps(aid)
            )
            assert "[Context Window]" not in hidden
        finally:
            stop_services(services)


def test_compaction_keeps_header_and_counts_hidden_chars() -> None:
    """A compacted tab keeps its header and reports the exact hidden char count."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            mgr = services["app_tab_mgr"]
            mgr.register_handler(APP, _ProbeHandler())
            tab_id, _ = mgr.open_app(aid, APP, tab_label="BIG", params={})
            before = mgr.get_open_app(tab_id, agent_id=aid).interface_text
            mgr.context_char_budget = 100

            ctx = mgr.get_agent_context(aid)
            hidden_counts = [
                int(n) for n in re.findall(r"compacted: (\d+) chars hidden", ctx)
            ]

            assert "[FAT:BIG]" in ctx          # header survives
            assert BODY not in ctx             # body is hidden
            assert 1 + len(BODY) in hidden_counts
            # Compaction is assembly-time only: storage is untouched and a
            # human re-rendering the tab still sees the full body.
            assert mgr.get_open_app(tab_id, agent_id=aid).interface_text == before
            assert BODY in mgr.refresh_interface(tab_id, agent_id=aid)
        finally:
            stop_services(services)
