"""Unbounded open-tab count defeats the global context budget (#259).

``open_app`` is the single choke point for the model ``open`` command, the
simulator and app-emitted ``_open_tabs``, yet it applies no per-agent count
cap. ``_apply_context_budget`` (#041) only collapses tab bodies through
``_compact_tab_section``, which deliberately keeps the ``[tab N]`` header, so
the assembled context has an O(N) header floor. Past ~300 tabs that floor alone
exceeds the 32,000-char budget and compaction can no longer bring the context
back under it (open issue #259).

These are observation smokes: structural facts only (tab/header/marker counts
and context length against the manager's own budget), never rendered wording,
ids or timestamps. The failure is pinned as a KNOWN BASELINE so a cap at
``open_app`` and/or dropping whole tab sections in the budget pass can flip the
last assertions.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, stop_services
from log_service import DbLogHandler

OPEN_COUNT = 1200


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


def test_few_open_tabs_render_inside_the_budget() -> None:
    """Control: a small tab set needs no compaction and stays under budget."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            aid = services["agent_mgr"].create_agent(name="tabs-budget-control").agent_id
            install_app(services, aid, "list_directory")
            for i in range(3):
                results = dispatch(services, aid, {
                    "command": "open", "app_id": "list_directory",
                    "params": {}, "tab_label": f"t{i}",
                })
                assert any(r.get("type") == "result" and r.get("command") == "open"
                           for r in results)

            context = services["app_tab_mgr"].get_agent_context(
                aid, notes_manager=services["notes_manager"])
            assert context.count("[tab ") >= 3
            assert len(context) < services["app_tab_mgr"].context_char_budget
            assert "[compacted:" not in context
        finally:
            stop_services(services)


def test_open_tab_headers_defeat_the_context_budget() -> None:
    """KNOWN BASELINE (#259): compacted bodies still leave an O(N) header floor.

    A fix that caps open tabs at ``open_app`` (or lets the budget drop whole
    low-priority tab sections behind a hidden-tabs marker) must keep the
    rebuilt context at/under budget; flip the last two assertions then.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            aid = services["agent_mgr"].create_agent(name="tabs-budget-baseline").agent_id
            install_app(services, aid, "list_directory")

            # open_app is the shared choke point named in the issue; bulk-open
            # through it exactly as runner/simulator/_open_tabs do.
            for i in range(OPEN_COUNT):
                services["app_tab_mgr"].open_app(
                    aid, "list_directory", tab_label=f"t{i}", params={},
                )

            tabs = services["app_tab_mgr"].list_open_apps(aid)
            app_tabs = [t for t in tabs if t.app_id == "list_directory"]
            assert len(app_tabs) == OPEN_COUNT

            context = services["app_tab_mgr"].get_agent_context(
                aid, notes_manager=services["notes_manager"])
            # The budget did try to collapse the app tab bodies ...
            assert context.count("[compacted:") > 0
            # ... but every header survives, so the context is still far over
            # the very budget the compaction pass was supposed to enforce.
            assert context.count("[tab ") >= OPEN_COUNT
            assert len(context) > services["app_tab_mgr"].context_char_budget
        finally:
            stop_services(services)
