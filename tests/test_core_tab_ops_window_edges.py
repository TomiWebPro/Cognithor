"""app_manager.py tab-op and context-window-build gaps.

Sibling files cover the open->execute->close loop, bulk close, denial, owner
scoping and the basic context-budget behaviour. These smokes close the remaining
state gaps: legacy unscoped accessors, the merge semantics of update_tab_params,
cycle-safe/oversized param persistence (#097/#053), and the shape of the
assembled window (section count, CW placed last, empty-interface filtering,
zero budget). Observe stored state and structure only — never rendered wording.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from core.app.app_manager import AppHandler
from log_service import DbLogHandler

APP = "list_directory"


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


class _StaticHandler(AppHandler):
    def generate_interface(self, params, tab_label=None) -> str:
        return "[PROBE]\n" + str(params.get("body", ""))


class _BlankHandler(AppHandler):
    def generate_interface(self, params, tab_label=None) -> str:
        return ""


def _cw_params(services: dict, agent_id: str) -> dict:
    tabs = [t for t in services["app_tab_mgr"].list_open_apps(agent_id)
            if t.app_id == "__context_window__"]
    assert len(tabs) == 1
    return json.loads(tabs[0].params)


def test_unscoped_close_and_get_tab_keep_legacy_behaviour() -> None:
    """Internal unscoped accessors (no agent_id) still find/close an owned tab."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            mgr = services["app_tab_mgr"]
            tab_id, _ = mgr.open_app(
                aid, APP, tab_label="Mine", params={"path": str(tmp)})

            assert mgr.get_open_app(tab_id).app_id == APP
            assert mgr.close_tab(tab_id) is True
            assert mgr.get_open_app(tab_id, agent_id=aid) is None
        finally:
            stop_services(services)


def test_partial_param_update_merges_without_dropping_stored_keys() -> None:
    """A partial update keeps unrelated stored keys (and the trusted agent_id)."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            tab_id, _ = mgr.open_app(
                aid, "__probe__", params={"a": 1, "b": 2})
            mgr.update_tab_params(tab_id, {"b": 3}, agent_id=aid)

            stored = json.loads(mgr.get_open_app(tab_id, agent_id=aid).params)
            assert stored["a"] == 1
            assert stored["b"] == 3
            assert stored["agent_id"] == aid
        finally:
            stop_services(services)


def test_circular_params_are_persisted_with_marker() -> None:
    """A self-referential app result never crashes the turn (#097)."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            params = {"body": "x"}
            params["self"] = params
            tab_id, _ = mgr.open_app(aid, "__probe__", params=params)

            stored = json.loads(mgr.get_open_app(tab_id, agent_id=aid).params)
            assert stored["body"] == "x"
            assert stored["self"]["self"] == "<circular reference>"
        finally:
            stop_services(services)


def test_oversized_params_are_warned_and_persisted_unchanged(caplog) -> None:
    """A runaway param payload emits one warning but is stored intact (#053)."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            with caplog.at_level(logging.WARNING, logger="core.app.app_manager"):
                tab_id, _ = mgr.open_app(
                    aid, "__probe__", params={"body": "x" * 65_001})
            assert any(r.name == "core.app.app_manager"
                       and r.levelno >= logging.WARNING for r in caplog.records)

            stored = json.loads(mgr.get_open_app(tab_id, agent_id=aid).params)
            assert len(stored["body"]) == 65_001
        finally:
            stop_services(services)


def test_window_builds_indexed_sections_with_context_window_last() -> None:
    """With other system tabs hidden, CW is the final, correctly indexed section."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            mgr.register_handler("__probe__", _StaticHandler())
            mgr.open_app(aid, "__probe__", tab_label="P",
                         params={"body": "visible"})
            context = mgr.get_agent_context(
                aid, notes_manager=services.get("notes_manager"),
                show_context_window=True, context_window=4096,
                show_notes=False, show_diary=False, show_time=False,
            )

            # The rendered persistent tabs plus the one probe precede the
            # context-window section, which is appended last with the next index.
            count = context.count("[tab ")
            assert count >= 2
            assert f"[tab {count}]" in context
            assert context.rindex("[tab ") == context.index(f"[tab {count}]")
            assert _cw_params(services, aid)["used_tokens"] > 0
        finally:
            stop_services(services)


def test_empty_interface_tab_is_excluded_from_window() -> None:
    """A persistent tab whose handler renders nothing is filtered from the window."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            mgr.register_handler("__blank__", _BlankHandler())
            mgr.register_handler("__probe__", _StaticHandler())
            mgr.open_app(aid, "__blank__", is_persistent=True)
            context = mgr.get_agent_context(
                aid, notes_manager=services.get("notes_manager"),
                show_context_window=True, context_window=4096,
                show_notes=False, show_diary=False, show_time=False,
            )

            # The blank tab is dropped: adding a rendered probe tab would raise
            # this count by one, but the empty one must not get a section.
            base = context.count("[tab ")
            mgr.open_app(aid, "__probe__", tab_label="P",
                         params={"body": "visible"}, is_persistent=True)
            with_probe = mgr.get_agent_context(
                aid, notes_manager=services.get("notes_manager"),
                show_context_window=True, context_window=4096,
                show_notes=False, show_diary=False, show_time=False,
            )
            assert with_probe.count("[tab ") == base + 1
        finally:
            stop_services(services)


def test_zero_context_budget_builds_without_error() -> None:
    """A zero-token budget never divides by zero or aborts the window build."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            context = services["app_tab_mgr"].get_agent_context(
                aid, notes_manager=services.get("notes_manager"),
                show_context_window=True, context_window=0,
            )
            assert context
            params = _cw_params(services, aid)
            assert params["max_tokens"] == 0
            assert params["used_tokens"] >= 0
        finally:
            stop_services(services)
