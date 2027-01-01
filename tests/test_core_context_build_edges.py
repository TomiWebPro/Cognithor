"""core/context window-build smokes for the two edges the sibling file misses.

test_core_context_window_build.py checks that the CW tab exists with a budget and
a stable count. This file observes two further contracts of the same assembly:
the reported token count includes the CW tab's own rendered section (#017), and
the soft context budget compacts only assembled text — never stored tab state
(#041). All observations are on stored params / returned context / DB writes.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from core.app.app_manager import AppHandler, _count_tokens
from log_service import DbLogHandler

APP = "list_directory"


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (harness artifact, see sibling file)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


class _SizedHandler(AppHandler):
    """Interface body length is controlled by the tab's ``n`` param."""

    def generate_interface(self, params, tab_label=None) -> str:
        return "[BIG]\n" + "x" * int(params.get("n", 0))


def _cw_used_tokens(services: dict, agent_id: str) -> int:
    tabs = [
        t for t in services["app_tab_mgr"].list_open_apps(agent_id)
        if t.app_id == "__context_window__"
    ]
    assert len(tabs) == 1
    return json.loads(tabs[0].params)["used_tokens"]


def test_context_window_count_includes_its_own_section() -> None:
    """#017: the persisted count matches a count of the returned context."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            context = mgr.get_agent_context(
                aid, notes_manager=services.get("notes_manager"),
                show_context_window=True, context_window=4096,
            )
            assert _cw_used_tokens(services, aid) == _count_tokens(context)

            # A fatter world raises the same reported count.
            install_app(services, aid, APP)
            mgr.register_handler(APP, _SizedHandler())
            mgr.open_app(aid, APP, tab_label="Fat", params={"n": 8000})
            fatter = mgr.get_agent_context(
                aid, notes_manager=services.get("notes_manager"),
                show_context_window=True, context_window=4096,
            )
            assert _cw_used_tokens(services, aid) > _count_tokens(context)
            assert _cw_used_tokens(services, aid) == _count_tokens(fatter)
        finally:
            stop_services(services)


def test_context_budget_compacts_assembled_text_only() -> None:
    """#041: the largest tab is collapsed in the build, not in storage."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            install_app(services, aid, APP)
            mgr.register_handler(APP, _SizedHandler())
            big, _ = mgr.open_app(aid, APP, tab_label="Big", params={"n": 20000})
            med, _ = mgr.open_app(aid, APP, tab_label="Med", params={"n": 10000})
            small, _ = mgr.open_app(aid, APP, tab_label="Small", params={"n": 100})
            stored_before = mgr.get_open_app(big, agent_id=aid).interface_text

            mgr.context_char_budget = 100_000
            generous = mgr.get_agent_context(aid, context_window=30_000)
            assert "[compacted:" not in generous
            assert "x" * 20000 in generous

            svc = mgr._svc
            real_execute = svc.execute
            updates: list[str] = []
            # The clock tab stores its new text whenever a second has passed
            # since the last render. That is no write of the compaction.
            clock = {t.id for t in mgr.list_open_apps(aid) if t.app_id == "__time__"}
            assert len(clock) == 1

            def spy(sql, params=None):
                if (sql.lstrip().upper().startswith("UPDATE AGENT_OPEN_APPS")
                        and clock.isdisjoint(params or ())):
                    updates.append(sql.split()[1].upper())
                return real_execute(sql, params)

            mgr.context_char_budget = 15_000
            svc.execute = spy
            try:
                tight = mgr.get_agent_context(aid, context_window=30_000)
            finally:
                svc.execute = real_execute

            # Only the largest body is hidden; smaller tabs and stored text stay.
            assert "[compacted:" in tight
            assert "x" * 20000 not in tight
            assert "x" * 10000 in tight
            assert "x" * 100 in tight
            assert updates == []
            assert mgr.get_open_app(big, agent_id=aid).interface_text == stored_before
            # The full body is still observable on a fresh render (no durable edit).
            assert "x" * 20000 in (mgr.refresh_interface(big, agent_id=aid) or "")
        finally:
            stop_services(services)
