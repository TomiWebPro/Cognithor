"""Regression tests for opening a context window with arbitrary params (#257)."""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, result_of, stop_services
from core.app.app_manager import _count_tokens
from log_service import DbLogHandler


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


def _window_tabs(services: dict, agent_id: str) -> list:
    return [t for t in services["app_tab_mgr"].list_open_apps(agent_id)
            if t.app_id == "__context_window__"]


def test_numeric_window_params_open_and_build_cleanly() -> None:
    """Control: ordinary numeric params open, persist and build a context."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            aid = services["agent_mgr"].create_agent(
                name="window-numeric", context_window=4096).agent_id

            results = dispatch(services, aid, {
                "command": "open", "app_id": "__context_window__",
                "params": {"used_tokens": 100, "max_tokens": 4096},
            })
            assert any(r.get("type") == "result" and r.get("command") == "open"
                       for r in results)

            stored = [json.loads(t.params) for t in _window_tabs(services, aid)]
            # The build replaces `used_tokens` with the live token count and
            # `max_tokens` with the agent's own window; both stay plain numbers.
            assert any(
                p.get("max_tokens") == 4096
                and isinstance(p.get("used_tokens"), (int, float))
                for p in stored
            )

            context = services["app_tab_mgr"].get_agent_context(
                aid, notes_manager=services["notes_manager"],
                show_context_window=True,
            )
            assert context
        finally:
            stop_services(services)


@pytest.mark.parametrize("params", [
    {"used_tokens": "abc"},
    {"max_tokens": "abc"},
])
def test_nonnumeric_window_params_recover_during_open_and_rebuild(params: dict) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            aid = services["agent_mgr"].create_agent(
                name="window-nonnumeric").agent_id

            results = dispatch(services, aid, {
                "command": "open", "app_id": "__context_window__", "params": params,
            })
            assert result_of(results, "open")["status"] == "opened"

            manager = services["app_tab_mgr"]
            context = manager.get_agent_context(aid, show_context_window=True)
            (tab,) = _window_tabs(services, aid)
            stored = json.loads(tab.params)
            assert stored["used_tokens"] == _count_tokens(context)
            assert stored["max_tokens"] == 4096
            assert stored["agent_id"] == aid
        finally:
            stop_services(services)
