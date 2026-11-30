"""``_find_tab_by_app_and_label()`` materializes the whole tab store (#432).

Issue #432 names the shared execute-path helper that loops over
``list_open_apps(agent_id)`` and reads only ``app_id`` / ``tab_label`` from every
record. ``list_open_apps`` is ``SELECT *`` and rebuilds a full
``AgentOpenAppRecord`` per row, including each tab's entire stored
``interface_text`` — so every ``_update_tabs`` entry pays a full-store fetch and
throws the other columns away.

Observation smokes, no wording snapshots: structural facts (the helper's loop
and the ``SELECT *`` it calls) plus a real multi-tab world with fat interfaces
where the lookup still returns the correct record with its full render intact.
Pinned as a KNOWN BASELINE so a projected query flips the structural checks
while the behavior contract stays green. No core/app edits.
"""

from __future__ import annotations

import inspect
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from core.app.app_manager import AppHandler, AppTabManager

APP = "list_directory"


class _SizedHandler(AppHandler):
    """Interface body length is controlled by the tab's ``n`` param."""

    def generate_interface(self, params, tab_label=None) -> str:
        return "[BIG]\n" + "x" * int(params.get("n", 0))


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (harness artifact)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if type(h).__name__ != "DbLogHandler"]
    try:
        yield
    finally:
        root.handlers = saved


def test_lookup_scans_the_full_store_and_list_open_apps_selects_star_known_baseline() -> None:
    """KNOWN BASELINE (#432): no projected query; the whole store is fetched."""
    helper = inspect.getsource(AppTabManager._find_tab_by_app_and_label)
    assert "for rec in self.list_open_apps(agent_id):" in helper
    assert "rec.app_id == app_id and rec.tab_label == tab_label" in helper
    assert "SELECT" not in helper  # no column projection

    listing = inspect.getsource(AppTabManager.list_open_apps)
    assert "SELECT * FROM agent_open_apps WHERE agent_id = ? ORDER BY opened_at" in listing
    assert "self._row_to_record(r)" in listing


def test_fat_tab_lookup_still_returns_the_matching_full_record_known_baseline() -> None:
    """KNOWN BASELINE (#432): behavior is unchanged despite the discarded columns."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            install_app(services, aid, APP)
            mgr.register_handler(APP, _SizedHandler())

            target, _ = mgr.open_app(
                aid, APP, tab_label="Target", params={"n": 20000}, is_persistent=True
            )
            mgr.open_app(
                aid, APP, tab_label="Other", params={"n": 10000}, is_persistent=True
            )
            mgr.open_app(
                aid, APP, tab_label="Third", params={"n": 5000}, is_persistent=True
            )
            # A context build materializes the stored render for persistent tabs.
            mgr.get_agent_context(aid)

            tabs = [r for r in mgr.list_open_apps(aid) if r.app_id == APP]
            assert len(tabs) == 3
            # list_open_apps really does materialize the full stored render.
            assert any(len(r.interface_text or "") >= 20000 for r in tabs)

            found = mgr._find_tab_by_app_and_label(aid, APP, "Target")
            assert found is not None
            assert found.id == target
            assert len(found.interface_text or "") >= 20000
            assert mgr._find_tab_by_app_and_label(aid, APP, "Missing") is None
        finally:
            stop_services(services)
