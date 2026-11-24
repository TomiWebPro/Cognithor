"""core/context window-build and tab-op edges the sibling files miss.

test_core_context_build_edges.py observes a *growing* world and test_core_tab_ops_window_edges.py
checks section ordering, but no smoke watches the token count fall when a fat
tab is closed, nor the single-line ``_format_section`` branch, nor the clean
no-op of mutating an unknown tab. These smokes close those three gaps.

Observe stored CW params, returned context structure and owned-tab state only —
never the wording of a rendered interface.
"""

from __future__ import annotations

import json
import logging
import re
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from core.app.app_manager import AppHandler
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


class _SizedHandler(AppHandler):
    def generate_interface(self, params, tab_label=None) -> str:
        return "x" * int(params.get("n", 0))


class _OneLineHandler(AppHandler):
    def generate_interface(self, params, tab_label=None) -> str:
        return "SINGLE-LINE-NO-NEWLINE"


class _MultiLineHandler(AppHandler):
    def generate_interface(self, params, tab_label=None) -> str:
        return "HEAD\nBODY"


def _cw_used_tokens(services: dict, agent_id: str) -> int:
    tabs = [t for t in services["app_tab_mgr"].list_open_apps(agent_id)
            if t.app_id == "__context_window__"]
    assert len(tabs) == 1
    return json.loads(tabs[0].params)["used_tokens"]


def test_window_token_count_shrinks_when_fat_tab_closes() -> None:
    """A shrinking world lowers the reported CW count and drops the fat body."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            mgr.register_handler("__sized__", _SizedHandler())
            fat, _ = mgr.open_app(aid, "__sized__", params={"n": 8000})

            mgr.get_agent_context(
                aid, notes_manager=services.get("notes_manager"),
                show_context_window=True, context_window=4096,
            )
            fat_used = _cw_used_tokens(services, aid)

            assert mgr.close_tab(fat, agent_id=aid) is True
            slim = mgr.get_agent_context(
                aid, notes_manager=services.get("notes_manager"),
                show_context_window=True, context_window=4096,
            )
            assert _cw_used_tokens(services, aid) < fat_used
            assert "x" * 8000 not in slim
        finally:
            stop_services(services)


def test_single_line_interface_gets_a_prefixed_tab_section() -> None:
    """A handler that renders no newline still yields a numbered tab section."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            mgr.register_handler("__one__", _OneLineHandler())
            mgr.register_handler("__multi__", _MultiLineHandler())
            mgr.open_app(aid, "__one__", is_persistent=True)
            mgr.open_app(aid, "__multi__", is_persistent=True)

            context = mgr.get_agent_context(aid, show_context_window=False)
            assert re.search(r"\[tab \d+\] SINGLE-LINE-NO-NEWLINE$",
                             context, flags=re.MULTILINE)
            # A multi-line interface is numbered once, on its first line only.
            assert re.search(r"\[tab \d+\] HEAD\nBODY$", context, flags=re.MULTILINE)
        finally:
            stop_services(services)


def test_mutating_unknown_tab_is_a_clean_noop() -> None:
    """Refresh/update on an unknown tab id neither raises nor creates a tab."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            assert mgr.refresh_interface("no-such-tab", agent_id=aid) is None
            mgr.update_tab_params("no-such-tab", {"x": 1}, agent_id=aid)
            assert mgr.get_open_app("no-such-tab", agent_id=aid) is None
        finally:
            stop_services(services)
