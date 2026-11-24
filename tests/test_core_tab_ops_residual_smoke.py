"""Smoke: residual AppTabManager tab-op branches.

Sibling tab smokes cover the open->execute->close loop, bulk close, owner
scope and budget exhaustion. This file pins branches they leave open:

* ``update_tab_params`` treating an unchanged merge as a no-op for storage
  while still invalidating the render cache (the side effect callers rely on),
* a partial param update preserving the keys it does not mention,
* bulk close removing only ephemeral tabs and evicting exactly their cache
  entries, and ``batch_list_open_apps`` scoping tabs per agent,
* the bulk-close *return count*, which still reports zero despite real deletes
  (a product bug, kept under xfail and reported — no product code changed).

Observations are tab rows, stored params and cache membership, never rendered
wording.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from core.app.app_manager import AppHandler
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


class _ParamHandler(AppHandler):
    """Render ``k`` so a stored-param change is directly observable."""

    def generate_interface(self, params, tab_label=None) -> str:
        return f"k={params.get('k', '')}\nbody"


def _setup(services: dict, agent_id: str) -> None:
    install_app(services, agent_id, APP)
    services["app_tab_mgr"].register_handler(APP, _ParamHandler())


def _stored_params(record) -> dict:
    return json.loads(record.params) if record.params else {}


def test_update_tab_params_noop_still_drops_render_cache() -> None:
    """An unchanged merge leaves storage alone but invalidates the cached render."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            _setup(services, aid)
            mgr = services["app_tab_mgr"]
            tab_id, _ = mgr.open_app(aid, APP, tab_label="N", params={"k": "v"})
            assert mgr.refresh_interface(tab_id, agent_id=aid) is not None
            assert tab_id in mgr._interface_cache

            mgr.update_tab_params(tab_id, {"k": "v"}, agent_id=aid)

            assert tab_id not in mgr._interface_cache
            record = mgr.get_open_app(tab_id, agent_id=aid)
            assert _stored_params(record) == {"k": "v", "agent_id": aid}
            assert "k=v" in mgr.refresh_interface(tab_id, agent_id=aid)
        finally:
            stop_services(services)


def test_update_tab_params_merges_partial_payload() -> None:
    """A partial update keeps untouched param keys instead of replacing them."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            _setup(services, aid)
            mgr = services["app_tab_mgr"]
            tab_id, _ = mgr.open_app(aid, APP, tab_label="M", params={"a": 1, "b": 2})

            mgr.update_tab_params(tab_id, {"b": 3}, agent_id=aid)

            assert _stored_params(mgr.get_open_app(tab_id, agent_id=aid)) == {
                "a": 1, "b": 3, "agent_id": aid,
            }
        finally:
            stop_services(services)


def test_bulk_close_removes_only_ephemeral_tabs_and_evicts_cache() -> None:
    """Both bulk closes skip persistent tabs and drop only closed tabs' caches."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            _setup(services, aid)
            mgr = services["app_tab_mgr"]
            eph, _ = mgr.open_app(aid, APP, tab_label="E", params={})
            persistent, _ = mgr.open_app(
                aid, APP, tab_label="P", params={}, is_persistent=True,
            )
            mgr.refresh_interface(eph, agent_id=aid)
            assert eph in mgr._interface_cache

            mgr.close_tabs_by_app(aid, APP)
            remaining = [t.id for t in mgr.list_open_apps(aid)]
            assert remaining == [persistent]
            assert eph not in mgr._interface_cache
            assert persistent in mgr._interface_cache  # untouched tab stays cached

            mgr.set_tab_persistence(persistent, False, agent_id=aid)
            mgr.close_all_tabs(aid)
            assert mgr.list_open_apps(aid) == []
            assert persistent not in mgr._interface_cache
        finally:
            stop_services(services)


def test_batch_list_open_apps_scopes_tabs_per_agent() -> None:
    """A batched read returns only each requested agent's own tabs."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            other = services["agent_mgr"].create_agent(name="tabs-other").agent_id
            install_app(services, aid, APP)
            install_app(services, other, APP)
            mgr = services["app_tab_mgr"]
            mine, _ = mgr.open_app(aid, APP, tab_label="mine", params={})
            theirs, _ = mgr.open_app(other, APP, tab_label="theirs", params={})

            assert mgr.batch_list_open_apps([]) == {}
            grouped = mgr.batch_list_open_apps([aid, other])
            assert [t.id for t in grouped[aid]] == [mine]
            assert [t.id for t in grouped[other]] == [theirs]
        finally:
            stop_services(services)


@pytest.mark.xfail(reason="product bug: SecureDbService has no `.changes` attribute, so bulk close returns 0 despite deleting tabs (core/app/app_manager.py:480,495)")
def test_bulk_close_count_reflects_deleted_tabs() -> None:
    """Bulk close should report how many ephemeral tabs it actually removed."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            _setup(services, aid)
            mgr = services["app_tab_mgr"]
            mgr.open_app(aid, APP, tab_label="E1", params={})
            mgr.open_app(aid, APP, tab_label="E2", params={})
            mgr.open_app(aid, APP, tab_label="P", params={}, is_persistent=True)

            by_app = mgr.close_tabs_by_app(aid, APP)
            mgr.set_tab_persistence(
                [t.id for t in mgr.list_open_apps(aid)][0], False, agent_id=aid,
            )
            all_tabs = mgr.close_all_tabs(aid)

            assert by_app == 2
            assert all_tabs == 1
        finally:
            stop_services(services)
