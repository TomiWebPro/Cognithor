"""Smoke: the legacy unscoped ``update_tab_params`` branch in app_manager.py.

Every sibling test passes an ``agent_id``, so the ``agent_id is None`` branch of
``AppTabManager.update_tab_params`` is untested: it resolves and writes the tab
by id alone, merges into existing params, skips an unchanged merge (without
churning ``updated_at``) but still invalidates the render cache, and funnels the
merged dict through ``_json_persist_safe``. A human reopening such a tab must
see the stored params, so these are state observations only.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from app_check import install_app, make_services, stop_services


def _open_tab(services: dict, aid: str) -> str:
    install_app(services, aid, "list_directory")
    services["app_tab_mgr"].open_app(
        aid, "list_directory", params={"a": 1}, is_persistent=False)
    return services["app_tab_mgr"].list_open_apps(aid)[0].id


def _row(services: dict, tab_id: str) -> dict:
    return dict(services["svc"].query_one(
        "SELECT params, updated_at FROM agent_open_apps WHERE id = ?", (tab_id,)))


def test_unscoped_update_merges_params_and_drops_render_cache() -> None:
    """An unscoped call merges into stored params and invalidates the cache."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            tab_id = _open_tab(services, aid)
            mgr.refresh_interface(tab_id, agent_id=aid)
            assert tab_id in mgr._interface_cache
            mgr.update_tab_params(tab_id, {"b": 2})  # no agent_id: legacy branch
            assert json.loads(_row(services, tab_id)["params"])["b"] == 2
            assert json.loads(_row(services, tab_id)["params"])["a"] == 1
            assert tab_id not in mgr._interface_cache
        finally:
            stop_services(services)


def test_unscoped_noop_keeps_updated_at_but_still_drops_cache() -> None:
    """An unchanged merge pays no write, yet callers still get a cache pop."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            tab_id = _open_tab(services, aid)
            mgr.update_tab_params(tab_id, {"b": 2})
            stored_at = _row(services, tab_id)["updated_at"]
            mgr.refresh_interface(tab_id, agent_id=aid)
            assert tab_id in mgr._interface_cache
            mgr.update_tab_params(tab_id, {"b": 2})  # no-op, still unscoped
            assert _row(services, tab_id)["updated_at"] == stored_at
            assert tab_id not in mgr._interface_cache
        finally:
            stop_services(services)


def test_unscoped_update_reaches_a_tab_a_scoped_update_cannot() -> None:
    """By id alone the legacy branch updates a tab owned by another agent."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            tab_id = _open_tab(services, aid)
            foreign = services["agent_mgr"].create_agent(name="foreign").agent_id
            install_app(services, foreign, "list_directory")
            mgr.update_tab_params(tab_id, {"scoped": 1}, agent_id=foreign)
            assert "scoped" not in json.loads(_row(services, tab_id)["params"])
            mgr.update_tab_params(tab_id, {"unscoped": 1})
            assert json.loads(_row(services, tab_id)["params"])["unscoped"] == 1
        finally:
            stop_services(services)


def test_unscoped_update_coerces_non_container_values() -> None:
    """A set/tuple nested in params is persisted as a JSON list, never raw."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            tab_id = _open_tab(services, aid)
            services["app_tab_mgr"].update_tab_params(
                tab_id, {"s": {1, 2}, "t": (1, "x")})  # no agent_id
            params = json.loads(_row(services, tab_id)["params"])
            assert sorted(params["s"]) == [1, 2]
            assert params["t"] == [1, "x"]
        finally:
            stop_services(services)
