"""Remaining AppTabManager branches: bulk-close cache, unscoped persistence,
and refresh_interfaces() with no records passed.

The sibling tab smokes assert tab-row state for close_all_tabs and only the
owner-scoped set_tab_persistence path, and always pass ``records=`` to
refresh_interfaces. These three close those branch gaps with state observations
(cache keys, is_persistent, stored interface_text), never wording.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from core.app.app_manager import AppHandler
from log_service import DbLogHandler

APP = "list_directory"
STALE = "STALE-SENTINEL"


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


class _StaticHandler(AppHandler):
    """Deterministic interface so a re-render is reproducible."""

    def generate_interface(self, params, tab_label=None) -> str:
        return "[PROBE]\n" + str(params.get("body", ""))


def test_close_all_tabs_invalidates_render_cache() -> None:
    """close_all_tabs drops cache keys for every ephemeral tab it removes."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            mgr = services["app_tab_mgr"]
            a, _ = mgr.open_app(aid, APP, tab_label="A", params={"path": str(tmp)})
            b, _ = mgr.open_app(aid, APP, tab_label="B", params={"path": str(tmp)})
            keep, _ = mgr.open_app(
                aid, APP, tab_label="K", params={"path": str(tmp)}, is_persistent=True,
            )
            # Seed the render cache for the two ephemeral tabs.
            for tab_id in (a, b):
                mgr._interface_cache.pop(tab_id, None)
                mgr.refresh_interface(tab_id, agent_id=aid)
            assert a in mgr._interface_cache and b in mgr._interface_cache

            mgr.close_all_tabs(aid)

            remaining = {t.id for t in mgr.list_open_apps(aid)}
            assert remaining == {keep}
            assert a not in mgr._interface_cache
            assert b not in mgr._interface_cache
            assert mgr.get_open_app(a, agent_id=aid) is None
        finally:
            stop_services(services)


def test_unscoped_set_tab_persistence_updates_owned_tab() -> None:
    """The legacy agent_id=None branch promotes/demotes the addressed tab."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            mgr = services["app_tab_mgr"]
            tab_id, _ = mgr.open_app(
                aid, APP, tab_label="P", params={"path": str(tmp)},
            )

            mgr.set_tab_persistence(tab_id, True)  # no agent_id -> legacy branch
            assert mgr.get_open_app(tab_id, agent_id=aid).is_persistent is True
            with pytest.raises(ValueError):
                mgr.close_tab(tab_id, agent_id=aid)

            mgr.set_tab_persistence(tab_id, False)
            assert mgr.get_open_app(tab_id, agent_id=aid).is_persistent is False
            assert mgr.close_tab(tab_id, agent_id=aid) is True
        finally:
            stop_services(services)


def test_refresh_interfaces_without_records_reloads_storage() -> None:
    """With records=None, refresh_interfaces reloads tabs and repairs stored text."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            mgr.register_handler("__probe__", _StaticHandler())
            tab_id, _ = mgr.open_app(
                aid, "__probe__", tab_label="P",
                params={"body": "v1"}, is_persistent=True,
            )
            mgr._interface_cache.pop(tab_id, None)
            mgr.refresh_interface(tab_id, agent_id=aid)  # seed authoritative text

            services["svc"].execute(
                "UPDATE agent_open_apps SET interface_text = ? WHERE id = ?",
                (STALE, tab_id),
            )
            mgr._interface_cache.pop(tab_id, None)

            mgr.refresh_interfaces(aid)  # no records -> list_open_apps branch

            assert mgr.get_open_app(tab_id, agent_id=aid).interface_text != STALE
        finally:
            stop_services(services)
