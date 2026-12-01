"""``list_open_tabs()`` copies every tab's full stored render (#291).

``AppHandlerContext.list_open_tabs`` is the sanctioned "read my own tab state"
accessor used by 30+ app executes. It delegates to
``AppTabManager.list_open_apps`` (``SELECT *``) and then rebuilds one plain dict
per tab, including ``"interface_text": rec.interface_text or ""`` — the entire
stored render. Almost every caller immediately discards that field (they only
read ``app_id`` / ``tab_label`` / ``params``); the two that do read it need only
``len()`` or a 400-char slice. The copy is pure per-tab allocation on the hot
execute path and scales with the agent's accumulated tab world.

Observation smokes: structural facts only (the field is present, byte-identical
to the stored render, and as large as that render), never interface wording.
The full materialization is pinned as a KNOWN BASELINE so a fix that adds an
opt-in flag (omitting ``interface_text`` by default) flips these assertions.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from core.app.app_manager import AppHandlerContext
from log_service import DbLogHandler

LONG_SNIPPET = "S" * 600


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


def _result(snippet: str) -> dict:
    return {
        "success": True,
        "query": "zebra",
        "tiers": "notes",
        "matches": [
            {"tier": "notes", "label": f"n{i}", "snippet": snippet, "created": "now"}
            for i in range(25)
        ],
        "match_count": 25,
        "returned_count": 25,
        "truncated": False,
    }


def _context(services: dict) -> AppHandlerContext:
    return AppHandlerContext(agent_app_mgr=services["agent_app_mgr"],
                             app_tab_mgr=services["app_tab_mgr"])


def test_list_open_tabs_omits_full_render_by_default() -> None:
    """FIXED (#291): the full stored render is opt-in, omitted by default.

    The default row carries the cheap ``interface_chars`` length instead of
    copying the whole render; ``include_interface=True`` restores the legacy
    byte-identical shape for callers that genuinely render the body.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "memory_search")
            mgr = services["app_tab_mgr"]

            # A persistent tab stores the rendered interface durably, so the
            # accessor has a full render to materialize into its dict.
            tab_id, _ = mgr.open_app(
                aid, "memory_search", tab_label="Bloat",
                params={"result": _result(LONG_SNIPPET)},
                is_persistent=True,
            )
            record = mgr.get_open_app(tab_id, agent_id=aid)
            assert record is not None and record.interface_text
            # NOTE: the stored render is itself snippet-capped by the app
            # renderer (earlier waste batch), so only its exact length —
            # not the raw snippet — is asserted below.

            tabs = _context(services).list_open_tabs(aid)
            mine = [t for t in tabs if t["id"] == tab_id]
            assert len(mine) == 1

            # Structural fact, not wording: the default row omits the
            # full render but reports its exact length; the opt-in row
            # restores the byte-identical body.
            assert "interface_text" not in mine[0]
            assert mine[0]["interface_chars"] == len(record.interface_text)
            assert mine[0]["interface_chars"] > 100
            legacy = [x for x in _context(services).list_open_tabs(
                aid, include_interface=True) if x["id"] == tab_id]
            assert len(legacy) == 1
            assert legacy[0]["interface_text"] == record.interface_text
        finally:
            stop_services(services)


def test_list_open_tabs_round_trips_fields_and_respects_max_tabs() -> None:
    """Control: the accessor still caps count and carries the other fields.

    A fix must remove only the redundant full-render copy, not change the rest
    of the sanctioned accessor's contract.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "memory_search")
            mgr = services["app_tab_mgr"]
            for label in ("one", "two"):
                mgr.open_app(aid, "memory_search", tab_label=label,
                             params={"result": _result("brief")},
                             is_persistent=True)

            ctx = _context(services)
            all_tabs = ctx.list_open_tabs(aid)
            assert len(all_tabs) == 2
            capped = ctx.list_open_tabs(aid, max_tabs=1)
            assert len(capped) == 1

            expected = {"id", "agent_id", "app_id", "tab_label", "params",
                        "interface_chars", "is_persistent", "opened_at", "updated_at"}
            assert expected.issubset(capped[0].keys())
            assert capped[0]["app_id"] == "memory_search"
            assert capped[0]["agent_id"] == aid
        finally:
            stop_services(services)
