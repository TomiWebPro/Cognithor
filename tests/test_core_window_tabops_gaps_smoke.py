"""Tab-op / window-build gaps: orphan note tabs and multi-tab compaction.

Two AppTabManager contracts had no smoke:

* ``sync_notes_tabs`` deletes a ``__note__`` tab whose note vanished
  out-of-band (every dispatch runs ``advance_turn``, which calls it);
* ``_apply_context_budget`` loops over *several* candidates (largest first),
  and never treats a non-persistent ``__``-prefixed system tab as a candidate.

Observations are state only (tab counts/ids, body presence, stored text) — never
rendered wording.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, result_of, stop_services
from core.app.app_manager import AppHandler
from log_service import DbLogHandler

APP = "list_directory"
LARGE_WINDOW = 40_000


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
    """Render a sized, label-bearing body so sections are identifiable by char."""

    def generate_interface(self, params, tab_label=None) -> str:
        ch = params.get("ch", "x")
        return f"[BIG:{tab_label}]\n" + ch * int(params.get("n", 0))


def _note_tabs(services: dict, aid: str) -> list:
    return [t for t in services["app_tab_mgr"].list_open_apps(aid) if t.app_id == "__note__"]


def _budget_needing_two_compactions(mgr, aid: str, sizes: tuple[int, ...]) -> None:
    """Pick a budget that needs the two largest bodies collapsed, not three."""
    mgr.context_char_budget = 10 ** 9
    generous_len = len(mgr.get_agent_context(aid, context_window=LARGE_WINDOW))
    largest, second = sizes[0], sizes[1]
    mgr.context_char_budget = generous_len - largest - second + 3000


def test_orphan_note_tab_removed_on_next_dispatch() -> None:
    """A note deleted out-of-band leaves its tab until the next dispatch syncs."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            created = dispatch(services, aid, {
                "command": "create_note", "title": "Orphan", "content": "x",
            })
            nid = result_of(created, "create_note")["note_id"]
            assert len(_note_tabs(services, aid)) == 1
            persistent_before = {
                t.id for t in mgr.list_open_apps(aid) if t.is_persistent
            }

            # Delete out-of-band: the tab still lingers until a turn boundary.
            services["notes_manager"].delete_note(nid, agent_id=aid)
            assert all(n["id"] != nid for n in services["notes_manager"].list_notes(aid))
            assert len(_note_tabs(services, aid)) == 1

            dispatch(services, aid, {"command": "tabs"})
            assert _note_tabs(services, aid) == []
            persistent_after = {
                t.id for t in mgr.list_open_apps(aid) if t.is_persistent
            }
            assert persistent_before <= persistent_after
        finally:
            stop_services(services)


def test_tight_budget_compacts_multiple_tabs_largest_first() -> None:
    """Two largest ephemeral bodies collapse; the smallest survives; no durable edit."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            install_app(services, aid, APP)
            mgr.register_handler(APP, _SizedHandler())
            sizes = (12000, 9000, 6000)
            for label, n in zip(("Big", "Mid", "Small"), sizes):
                mgr.open_app(aid, APP, tab_label=label, params={"n": n})

            mgr.context_char_budget = 10 ** 9
            ctx_generous = mgr.get_agent_context(aid, context_window=LARGE_WINDOW)
            for n in sizes:
                assert "x" * n in ctx_generous

            _budget_needing_two_compactions(mgr, aid, sizes)
            ctx_tight = mgr.get_agent_context(aid, context_window=LARGE_WINDOW)

            assert ctx_tight.count("[compacted:") >= 2
            assert "x" * sizes[0] not in ctx_tight
            assert "x" * sizes[1] not in ctx_tight
            assert "x" * sizes[2] in ctx_tight  # smallest survived

            # Compaction is ephemeral: a fresh generous build restores full bodies.
            mgr.context_char_budget = 10 ** 9
            ctx_again = mgr.get_agent_context(aid, context_window=LARGE_WINDOW)
            for n in sizes:
                assert "x" * n in ctx_again
        finally:
            stop_services(services)


def test_nonpersistent_system_tab_is_not_a_compaction_candidate() -> None:
    """A ``__``-prefixed non-persistent tab keeps its body while a normal tab folds."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            install_app(services, aid, APP)
            mgr.register_handler(APP, _SizedHandler())
            mgr.register_handler("__sysfat__", _SizedHandler())

            mgr.open_app(aid, "__sysfat__", tab_label="Sys", params={"n": 8000, "ch": "s"})
            mgr.open_app(aid, APP, tab_label="Normal", params={"n": 8000, "ch": "x"})

            mgr.context_char_budget = 10 ** 9
            generous_len = len(mgr.get_agent_context(aid, context_window=LARGE_WINDOW))
            # A compacted section keeps its marker and a 200-char preview, so one
            # collapsed body saves a little less than its full length.
            mgr.context_char_budget = generous_len - (8000 - 400)

            ctx = mgr.get_agent_context(aid, context_window=LARGE_WINDOW)
            assert "[compacted:" in ctx
            assert "s" * 8000 in ctx      # system tab body intact
            assert "x" * 8000 not in ctx  # normal app tab collapsed

            # Neither stored body was rewritten by compaction.
            mgr.context_char_budget = 10 ** 9
            ctx_again = mgr.get_agent_context(aid, context_window=LARGE_WINDOW)
            assert "s" * 8000 in ctx_again
            assert "x" * 8000 in ctx_again
        finally:
            stop_services(services)
