"""Unbounded ``__note__`` tabs bypass the context budget (#258).

``sync_notes_tabs`` opens one ``__note__`` tab per stored note with no count
cap, and every ``__``-prefixed tab is exempt from ``_apply_context_budget``.
Notes are agent-created and ``max_interactions`` is int-coerced but never
clamped on either dispatch path, so an agent can both grow the tab count and
make the notes immortal. The per-note body/title caps (#199/#251) do not help:
the bloat is tab count x fixed per-tab scaffolding, and none of those tabs is
eligible for compaction (open issue #258).

These are observation smokes: structural facts only (tab counts, context
length against the manager's own budget, presence of our sentinel bodies,
absence of compaction markers), never rendered wording, ids or timestamps.
The leak is pinned as a KNOWN BASELINE so a cap on the note tab count and/or
the lifetime ceiling can flip the last assertions.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from log_service import DbLogHandler

SENTINEL = "NOTE-BUDGET-SENTINEL-258"
MAX_INTERACTIONS = 10**9
NOTE_COUNT = 120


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


def _context(services: dict, agent_id: str) -> str:
    return services["app_tab_mgr"].get_agent_context(
        agent_id, notes_manager=services["notes_manager"], show_notes=True,
    )


def _note_tab_count(services: dict, agent_id: str) -> int:
    return sum(1 for t in services["app_tab_mgr"].list_open_apps(agent_id)
               if t.app_id == "__note__")


def test_few_bounded_notes_render_inside_the_budget() -> None:
    """Control: ordinary short-lived notes render in full, under budget."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            aid = services["agent_mgr"].create_agent(name="notes-budget-control").agent_id
            for i in range(3):
                dispatch(services, aid, {
                    "command": "create_note",
                    "title": f"n{i}", "content": f"{SENTINEL}-{i}",
                    "max_interactions": 10,
                })

            assert _note_tab_count(services, aid) == 3
            context = _context(services, aid)
            budget = services["app_tab_mgr"].context_char_budget
            assert len(context) < budget
            assert all(f"{SENTINEL}-{i}" in context for i in range(3))
            assert "[compacted:" not in context
        finally:
            stop_services(services)


def test_unbounded_note_tabs_defeat_the_context_budget(monkeypatch) -> None:
    """FIXED (#258): note lifetimes clamp and per-note tabs render capped.

    The shared choke points clamp ``max_interactions`` (even for direct
    manager writes), a capped number of note tabs render per rebuild, and compacted
    note bodies count toward the budget — the context stays under budget
    with a visible hidden-notes marker.
    """
    from core.agent.command_input import NOTE_MAX_INTERACTIONS_CAP
    from core.app import app_manager, context_render

    shown = 50  # below NOTE_COUNT, so the cap has something to hide
    for module in (app_manager, context_render):
        monkeypatch.setattr(module, "_MAX_NOTE_TABS_PER_CONTEXT", shown)
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            aid = services["agent_mgr"].create_agent(name="notes-budget-baseline").agent_id

            # Bulk-seed at the same store the dispatch paths write to, then use
            # one real dispatch to pin that the funnel also stores the clamped
            # lifetime (ceiling enforced on every path).
            for i in range(NOTE_COUNT - 1):
                services["notes_manager"].create_note(
                    aid, title=f"n{i}", content=f"{SENTINEL}-{i}",
                    max_interactions=MAX_INTERACTIONS,
                )
            dispatch(services, aid, {
                "command": "create_note",
                "title": f"n{NOTE_COUNT - 1}",
                "content": f"{SENTINEL}-{NOTE_COUNT - 1}",
                "max_interactions": MAX_INTERACTIONS,
            })

            notes = services["notes_manager"].list_notes(aid)
            assert len(notes) == NOTE_COUNT
            assert all(n["max_interactions"] == NOTE_MAX_INTERACTIONS_CAP for n in notes)

            assert _note_tab_count(services, aid) == NOTE_COUNT
            context = _context(services, aid)
            budget = services["app_tab_mgr"].context_char_budget
            assert len(context) <= budget + 500
            assert f"+{NOTE_COUNT - shown} more notes" in context
        finally:
            stop_services(services)
