"""Regression tests for the context-window fallback count (#298)."""

from __future__ import annotations

import builtins
import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from core.app import app_manager as app_manager_mod
from log_service import DbLogHandler

# A full assembled context in a fresh harness is ~1 KB; a section is far smaller.
FULL_CONTEXT_MIN = 800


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


@pytest.fixture(autouse=True)
def _force_token_fallback(monkeypatch):
    """Pin the deployed no-tiktoken branch deterministically."""
    monkeypatch.setattr(app_manager_mod, "_TIKTOKEN_ENCODING", None)
    monkeypatch.setattr(app_manager_mod, "_TIKTOKEN_AVAILABLE", False)


def test_fallback_measures_the_body_without_building_full_candidates(monkeypatch) -> None:
    """The fallback counts the large body and the small window section separately."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            mgr = services["app_tab_mgr"]

            real_len = builtins.len
            measured: list[int] = []

            def spy_len(obj):
                n = real_len(obj)
                if isinstance(obj, str) and n >= FULL_CONTEXT_MIN:
                    measured.append(n)
                return n

            # The loop lives in app_manager's globals, so a module-level len
            # spy observes exactly which strings that path chooses to count.
            monkeypatch.setattr(app_manager_mod, "len", spy_len, raising=False)

            context = mgr.get_agent_context(
                aid, notes_manager=services["notes_manager"],
                show_context_window=True,
            )

            # Control (#017/#157): the finalized count still matches the
            # returned context exactly, and the CW tab is present once.
            cw_tabs = [t for t in mgr.list_open_apps(aid)
                       if t.app_id == "__context_window__"]
            assert real_len(cw_tabs) == 1
            stored = json.loads(cw_tabs[0].params)
            assert stored["used_tokens"] == real_len(context) // 4

            assert measured
            assert all(length < real_len(context) for length in measured)
        finally:
            stop_services(services)


def test_loop_rerenders_cw_across_multiple_candidate_counts(monkeypatch) -> None:
    """The same final token count is rendered and persisted."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            mgr = services["app_tab_mgr"]
            cw_handler = mgr._handlers["__context_window__"]

            seen: list[int] = []
            original = cw_handler.generate_interface

            def spy(params, tab_label=None):
                seen.append(params.get("used_tokens"))
                return original(params, tab_label=tab_label)

            monkeypatch.setattr(cw_handler, "generate_interface", spy)

            context = mgr.get_agent_context(
                aid, notes_manager=services["notes_manager"],
                show_context_window=True,
            )

            assert seen
            assert seen[-1] == builtins.len(context) // 4
            # #017: the loop iterates to a fixed point; the last two renders
            # agree on the final count (an extra pass only confirms it).
            assert seen[-1] == seen[-2], seen
            assert seen[-1] != seen[0], seen

            # #298: the loop still rerenders the CW section at multiple
            # candidate counts before it converges.
            assert builtins.len(seen) >= 4, seen
            assert builtins.len(set(seen[:-1])) >= 2, seen
        finally:
            stop_services(services)
