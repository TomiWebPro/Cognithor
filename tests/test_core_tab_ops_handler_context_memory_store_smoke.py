"""Smoke: AppHandlerContext's memory-tier and per-app record-store accessors.

The tab-state handlers read memory through ``get_memory_tiers`` and persist
their own rows through ``app_store`` (core/app/app_manager.py:248-308), yet no
test drives either accessor at the core level: ``test_apps_memory_search`` only
observes the handler's match count and the cron/notify smokes only observe
handler output. This file pins the returned tuple shape, tier/limit guards and
the agent+app scoping of the store.

Observations are returned tuples/dicts and row counts — never rendered wording.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from core.app.app_manager import AppHandlerContext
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


def _context(services: dict) -> AppHandlerContext:
    return AppHandlerContext(agent_app_mgr=services["agent_app_mgr"],
                             app_tab_mgr=services["app_tab_mgr"])


def test_get_memory_tiers_notes_and_diary_shape_and_limit() -> None:
    """Notes and diary tiers return bounded (label, text, created_at) tuples."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            notes = services["notes_manager"]
            notes.create_note(aid, title="alpha", content="alpha-body")
            notes.create_note(aid, title="beta", content="beta-body")
            services["diary_svc"].append_diary(aid, "diary-one")
            services["diary_svc"].append_diary(aid, "diary-two")
            ctx = _context(services)

            note_rows = ctx.get_memory_tiers(aid, "notes")
            assert len(note_rows) == 2
            assert all(len(r) == 3 for r in note_rows)
            assert {r[0] for r in note_rows} == {"alpha", "beta"}
            assert {r[1] for r in note_rows} == {
                "alpha\nalpha-body", "beta\nbeta-body",
            }
            assert all(r[2] for r in note_rows)
            assert len(ctx.get_memory_tiers(aid, "notes", limit=1)) == 1

            # Diary entries accumulate into one row per day, so both appends
            # show up as a single tier row with combined searchable text.
            diary_rows = ctx.get_memory_tiers(aid, "diary")
            assert len(diary_rows) == 1
            assert all(len(r) == 3 and r[0] and r[2] for r in diary_rows)
            assert "diary-one" in diary_rows[0][1] and "diary-two" in diary_rows[0][1]
            assert len(ctx.get_memory_tiers(aid, "diary", limit=1)) == 1
        finally:
            stop_services(services)


def test_get_memory_tiers_past_actions_and_guards() -> None:
    """The past_actions tier is bounded and unknown tiers/agents yield nothing."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            pa = services["past_actions_svc"]
            pa.record_action(aid, "user", "needle-one", app_id="my_app")
            pa.record_action(aid, "assistant", "needle-two")
            ctx = _context(services)

            rows = ctx.get_memory_tiers(aid, "past_actions")
            assert len(rows) == 2
            assert all(len(r) == 3 and r[2] for r in rows)
            assert {r[0] for r in rows} == {"USER [my_app]", "ASSISTANT"}
            # Tier text is searchable text, not a pinned rendering: both needles
            # and the app attribution must be present somewhere in it.
            joined = "\n".join(r[1] for r in rows)
            assert "needle-one" in joined and "needle-two" in joined
            assert "my_app" in joined
            assert len(ctx.get_memory_tiers(aid, "past_actions", limit=1)) == 1

            foreign = services["agent_mgr"].create_agent(name="foreign").agent_id
            assert ctx.get_memory_tiers(foreign, "past_actions") == []
            assert ctx.get_memory_tiers(aid, "bogus-tier") == []
            assert ctx.get_memory_tiers("", "notes") == []
            assert AppHandlerContext().get_memory_tiers(aid, "notes") == []
        finally:
            stop_services(services)


def test_app_store_is_agent_and_app_scoped_and_skips_corrupt_rows() -> None:
    """app_store returns an isolated store; malformed JSON rows are ignored."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            ctx = _context(services)
            store = ctx.app_store(aid, "cron_job")
            assert store is not None
            store.put("r1", {"k": 1})
            store.put("r2", {"k": 2})
            assert store.get("r1") == {"k": 1}
            assert sorted(r["k"] for r in store.all()) == [1, 2]
            assert store.get("absent") is None

            other_app = ctx.app_store(aid, "notify")
            assert other_app is not None and other_app.all() == []
            foreign = services["agent_mgr"].create_agent(name="foreign").agent_id
            assert ctx.app_store(foreign, "cron_job").all() == []

            # A corrupt blob is silently skipped by both read paths.
            store.put("bad", {"k": 3})
            services["svc"].execute(
                "UPDATE agent_app_records SET data = ? "
                "WHERE agent_id = ? AND app_id = ? AND record_id = ?",
                ("{not-json", aid, "cron_job", "bad"),
            )
            assert store.get("bad") is None
            assert sorted(r["k"] for r in store.all()) == [1, 2]

            assert store.delete("r1") is True
            assert store.delete("r1") is False
            # The corrupt row is still stored (only skipped on read), so clear
            # reports both remaining rows.
            assert store.clear() == 2
            assert store.all() == []

            assert AppHandlerContext().app_store(aid, "cron_job") is None
            assert ctx.app_store("", "cron_job") is None
        finally:
            stop_services(services)
