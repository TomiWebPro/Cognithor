"""Smoke: residual AppTabManager tab-op + context-window build branches.

Siblings cover the open->execute->close protocol, bulk close, owner scope and
budget compaction. This file pins branches they leave open:

* closing one tab evicts only that tab's cached render,
* a colliding generated tab id is retried until a unique one is produced,
* tab listing is ordered by ``opened_at`` (single and batch reads),
* a malformed app-emitted ``_open_tabs`` spec is skipped, not fatal to the batch,
* persistent system tabs render before ephemeral app tabs in the window,
* the diary tab's 1200-char char tail cap (distinct from its 12-line cap).

Observations are tab rows, cache membership and stored/rendered structure —
never a snapshot of exact wording.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

import core.app.app_manager as app_manager
from app_check import install_app, make_services, stop_services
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


def _setup(services: dict, agent_id: str) -> None:
    install_app(services, agent_id, APP)


def test_close_tab_evicts_only_its_render_cache() -> None:
    """A single close_tab drops just the closed tab from the render cache."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            _setup(services, aid)
            mgr = services["app_tab_mgr"]
            first, _ = mgr.open_app(aid, APP, tab_label="first", params={})
            second, _ = mgr.open_app(aid, APP, tab_label="second", params={})
            mgr.refresh_interface(first, agent_id=aid)
            mgr.refresh_interface(second, agent_id=aid)
            assert first in mgr._interface_cache and second in mgr._interface_cache

            mgr.close_tab(first, agent_id=aid)

            assert first not in mgr._interface_cache
            assert second in mgr._interface_cache
        finally:
            stop_services(services)


def test_open_app_retries_colliding_generated_tab_id(monkeypatch) -> None:
    """A generated id already in use is skipped; the next fresh id is stored."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            _setup(services, aid)
            mgr = services["app_tab_mgr"]
            mgr._svc.execute(
                "INSERT INTO agent_open_apps (id, agent_id, app_id, params) VALUES (?,?,?,?)",
                ("takenid", aid, APP, "{}"),
            )
            sequence = iter(["takenid", "freshid"])
            monkeypatch.setattr(app_manager, "generate_tab_id", lambda: next(sequence))

            tab_id, _ = mgr.open_app(aid, APP, tab_label="retry", params={})

            assert tab_id == "freshid"
            assert mgr.get_open_app(tab_id, agent_id=aid) is not None
        finally:
            stop_services(services)


def test_tab_listing_is_ordered_by_opened_at() -> None:
    """Both single-agent and batch listing order tabs by opened_at, not insertion."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            _setup(services, aid)
            mgr = services["app_tab_mgr"]
            late, _ = mgr.open_app(aid, APP, tab_label="late", params={})
            early, _ = mgr.open_app(aid, APP, tab_label="early", params={})
            mgr._svc.execute(
                "UPDATE agent_open_apps SET opened_at='2020-01-01' WHERE id=?", (early,))
            mgr._svc.execute(
                "UPDATE agent_open_apps SET opened_at='2021-01-01' WHERE id=?", (late,))

            assert [t.id for t in mgr.list_open_apps(aid)] == [early, late]
            assert [t.id for t in mgr.batch_list_open_apps([aid])[aid]] == [early, late]
        finally:
            stop_services(services)


def test_bad_open_tab_spec_does_not_abort_the_batch() -> None:
    """A malformed _open_tabs entry is skipped; later valid entries still open."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            _setup(services, aid)
            mgr = services["app_tab_mgr"]
            before = len(mgr.list_open_apps(aid))

            mgr.process_tab_operations({"_open_tabs": [
                {},
                {"app_id": APP, "tab_label": "valid", "params": {}},
            ]}, aid)

            after = mgr.list_open_apps(aid)
            assert len(after) == before + 1
            assert [t.tab_label for t in after] == ["valid"]
        finally:
            stop_services(services)


def test_context_renders_persistent_tabs_before_ephemeral() -> None:
    """The assembled window lists persistent system tabs ahead of app tabs."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            _setup(services, aid)
            mgr = services["app_tab_mgr"]
            mgr.open_app(aid, APP, tab_label="EPH", params={})

            ctx = mgr.get_agent_context(
                aid, notes_manager=services["notes_manager"],
                show_time=True, show_notes=True, show_diary=True,
                show_context_window=True,
            )

            assert ctx.find("[__time__]") < ctx.find(f"[{APP}] (EPH)")
        finally:
            stop_services(services)


def test_diary_tab_renders_bounded_char_tail() -> None:
    """A diary entry over the char cap renders only its tail."""
    from core.diary.diary_handler import _DIARY_TAB_MAX_CHARS

    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            filler = _DIARY_TAB_MAX_CHARS // 3
            content = (
                "HEAD" + "X" * filler + "\n"
                + "MID" + "Y" * filler + "\n"
                + "TAIL" + "Z" * filler
            )
            services["diary_svc"].append_diary(aid, content)
            mgr = services["app_tab_mgr"]
            mgr.get_agent_context(
                aid, notes_manager=services["notes_manager"],
                show_time=True, show_notes=True, show_diary=True,
                show_context_window=True,
            )
            tab = [t for t in mgr.list_open_apps(aid) if t.app_id == "__diary__"][0]
            text = mgr.refresh_interface(tab.id, agent_id=aid) or tab.interface_text or ""

            lines = text.splitlines()
            body = [ln[2:] for ln in lines
                    if ln.startswith("  ") and not ln.startswith("  [")
                    and not ln.startswith("  Status:")
                    and not ln.startswith("  Today:")
                    and not ln.startswith("  Entry:")
                    and not ln.startswith("  ...")
                    and not ln.startswith("  Commands:")]
            assert len("\n".join(body)) <= _DIARY_TAB_MAX_CHARS
            assert "HEAD" not in text
            assert "TAIL" in text
        finally:
            stop_services(services)
