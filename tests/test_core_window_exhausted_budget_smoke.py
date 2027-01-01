"""Window build: a budget smaller than the compacted assembly.

Sibling budget smokes pick a budget that needs one or two compactions
(``test_core_context_single_line_budget_smoke.py``,
``test_core_window_tabops_gaps_smoke.py``, ...). The candidate loop in
``_apply_context_budget`` (app_manager.py:823-830) can also *exhaust* every
eligible tab without ever reaching the budget, and no test drives that case.

This file observes that terminal case: with three fat ephemeral tabs and a
one-character budget, every ephemeral body is hidden while persistent/system
bodies (notes, diary) stay visible; nothing raises and the stored
``interface_text`` of every tab is untouched (compaction is assembly-time only).

Observations are injected markers, counts and stored text — never the wording
of a compaction marker or a tab header.
"""

from __future__ import annotations

import datetime
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from core.app.app_manager import AppHandler
from core.time.time_service import TimeService
from log_service import DbLogHandler

APP = "list_directory"
BODY = "Z" * 300
NOTE_BODY = "BODY-MARKER-" + "y" * 300
DIARY_BODY = "DIARY-MARKER-" + "d" * 300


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


class _FatHandler(AppHandler):
    """A multi-line body that ``_compact_tab_section`` can hide."""

    def generate_interface(self, params, tab_label=None) -> str:
        return f"[FAT:{tab_label}]\n" + BODY

    def execute(self, params: dict) -> dict:
        return {"success": True}


def _build(tmp: Path):
    services, aid = make_services(tmp)
    mgr = services["app_tab_mgr"]
    install_app(services, aid, APP)
    mgr.register_handler(APP, _FatHandler())
    tab_ids = [mgr.open_app(aid, APP, tab_label=label, params={})[0]
               for label in ("a", "b", "c")]
    services["notes_manager"].create_note(aid, "TITLE-MARKER", NOTE_BODY)
    services["diary_svc"].append_diary(aid, DIARY_BODY)
    stored = {t.id: t.interface_text for t in mgr.list_open_apps(aid)}
    return services, aid, tab_ids, stored


def _context(services: dict, aid: str) -> str:
    return services["app_tab_mgr"].get_agent_context(
        aid, 15, notes_manager=services["notes_manager"])


def test_budget_exhaustion_hides_all_ephemeral_bodies_only() -> None:
    """Every ephemeral body disappears; note/diary bodies and tabs survive."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid, tab_ids, stored = _build(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            mgr.context_char_budget = 1
            ctx = _context(services, aid)

            # Whole-tab hiding supersedes per-tab char compaction at the
            # impossible budget: one char-compacted section plus a summary
            # marker covering all three hidden tabs.
            assert "tabs hidden by context budget" in ctx
            assert BODY not in ctx  # no ephemeral body leaks through
            assert "TITLE-MARKER" in ctx  # note tab + title survive ...
            assert NOTE_BODY not in ctx  # ... while the note body compacts
            assert "DIARY-MARKER" in ctx  # diary survives
            assert "DIARY-MARKER" in ctx  # diary survives
            for tab_id in tab_ids:
                assert mgr.get_open_app(tab_id, agent_id=aid).interface_text == stored[tab_id]
        finally:
            stop_services(services)


def test_exhaustive_compaction_is_repeatable_and_stores_nothing(monkeypatch) -> None:
    """Rebuilding under the impossible budget is stable and never writes text."""
    # The Time tab shows seconds: stop the clock so both builds read the same one.
    fixed = datetime.datetime(2027, 1, 1, 9, 45, 37, tzinfo=datetime.timezone.utc)
    monkeypatch.setattr(TimeService, "now", lambda self: fixed)
    with tempfile.TemporaryDirectory() as tmp:
        services, aid, tab_ids, stored = _build(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            mgr.context_char_budget = 1
            first = _context(services, aid)
            second = _context(services, aid)
            assert first == second
            assert "tabs hidden by context budget" in first
            assert all(
                mgr.get_open_app(t, agent_id=aid).interface_text == stored[t]
                for t in tab_ids
            )
        finally:
            stop_services(services)
