"""Tab ops: the unmatched-target branches of _update_tabs and refresh_interface.

agent.md (Testing rules) says to observe, not assert wording. This file drives
``AppTabManager`` directly and observes tab counts, stored params and rendered
interface text — never the prose a handler emits. The sibling tab-op smokes pin
the success paths (matching label, read/update persistence, turn boundaries);
the two guards below are still uncovered:

* ``process_tab_operations`` with an ``_update_tabs`` spec whose label matches
  no open tab — the ``existing is None`` no-op branch (core/app/app_manager.py:674).
* ``refresh_interface`` called with a foreign agent id — the owner-scoped lookup
  must return None and leave the real tab untouched (app_manager.py:679).

A matching-label control keeps the no-op assertion from being vacuous.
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
    """Render the ``k`` param so a no-op vs a real update is directly visible."""

    def generate_interface(self, params, tab_label=None) -> str:
        return f"k={params.get('k', '')}\nbody"


def _setup(services: dict, agent_id: str) -> None:
    install_app(services, agent_id, APP)
    services["app_tab_mgr"].register_handler(APP, _ParamHandler())


def _tab(services: dict, agent_id: str, tab_id: str):
    return services["app_tab_mgr"].get_open_app(tab_id, agent_id=agent_id)


def _stored_k(record) -> str:
    return json.loads(record.params).get("k")


def test_update_tabs_unmatched_label_is_clean_noop() -> None:
    """An _update_tabs spec for a label that is not open changes nothing."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            _setup(services, aid)
            mgr = services["app_tab_mgr"]
            tab_id, _ = mgr.open_app(aid, APP, tab_label="Mine", params={"k": "orig"})

            mgr.process_tab_operations({"_update_tabs": [{
                "app_id": APP, "tab_label": "NO_SUCH_LABEL", "params": {"k": "changed"},
            }]}, aid)

            tabs = mgr.list_open_apps(aid)
            assert len(tabs) == 1
            record = _tab(services, aid, tab_id)
            assert _stored_k(record) == "orig"
            assert "k=orig" in mgr.refresh_interface(tab_id, agent_id=aid)
        finally:
            stop_services(services)


def test_update_tabs_matching_label_still_updates() -> None:
    """Control: the same spec with the correct label *does* update the tab."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            _setup(services, aid)
            mgr = services["app_tab_mgr"]
            tab_id, _ = mgr.open_app(aid, APP, tab_label="Mine", params={"k": "orig"})

            mgr.process_tab_operations({"_update_tabs": [{
                "app_id": APP, "tab_label": "Mine", "params": {"k": "changed"},
            }]}, aid)

            assert len(mgr.list_open_apps(aid)) == 1
            assert _stored_k(_tab(services, aid, tab_id)) == "changed"
            assert "k=changed" in mgr.refresh_interface(tab_id, agent_id=aid)
        finally:
            stop_services(services)


def test_refresh_interface_foreign_agent_is_noop() -> None:
    """A foreign-agent refresh returns None and leaves the owner's tab intact."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            _setup(services, aid)
            mgr = services["app_tab_mgr"]
            tab_id, _ = mgr.open_app(aid, APP, tab_label="Mine", params={"k": "mine"})
            foreign = services["agent_mgr"].create_agent(name="foreign").agent_id

            result = mgr.refresh_interface(tab_id, agent_id=foreign)

            assert result is None
            assert _tab(services, aid, tab_id) is not None
            assert mgr.list_open_apps(foreign) == []  # nothing leaked into the foreign view
            assert "k=mine" in mgr.refresh_interface(tab_id, agent_id=aid)
        finally:
            stop_services(services)
