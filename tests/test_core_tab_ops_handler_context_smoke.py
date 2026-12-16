"""Smoke: the AppHandlerContext read path for an app's own tab state (issue #163).

Handlers must read their own tabs/config through ``AppHandlerContext`` instead of
reaching into frozen-core SQL. Sibling tab smokes exercise ``AppTabManager``
directly; this file pins the accessor itself:

* config lookup (valid JSON, no installed record, malformed stored JSON),
* the agent-scoped, dict-projected tab list and its ``max_tabs`` cap,
* non-dict ``params`` on ``open_app`` collapsing to the trusted agent id, and
* ``update_tab_params`` recovering from a corrupt stored params blob.

Observations are stored rows/params and returned dicts, never rendered wording.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from core.app.app_manager import AppHandlerContext
from log_service import DbLogHandler

APP = "write_to_file"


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


def test_handler_context_reports_own_tabs_and_app_config() -> None:
    """Config and tab reads are agent-scoped, projected and bounded."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            services["agent_app_mgr"].set_app_config(
                aid, APP, json.dumps({"max_file_bytes": 12})
            )
            mgr = services["app_tab_mgr"]
            mgr.open_app(agent_id=aid, app_id=APP, tab_label="A", params={})
            mgr.open_app(agent_id=aid, app_id=APP, tab_label="B", params={})
            ctx = AppHandlerContext(
                agent_app_mgr=services["agent_app_mgr"], app_tab_mgr=mgr
            )

            assert ctx.get_app_config(aid, APP) == {"max_file_bytes": 12}
            assert ctx.get_app_config(aid, "file_search") is None
            services["agent_app_mgr"].set_app_config(aid, APP, "{not-json")
            assert ctx.get_app_config(aid, APP) is None

            tabs = [t for t in ctx.list_open_tabs(aid) if t["app_id"] == APP]
            assert [t["tab_label"] for t in tabs] == ["A", "B"]
            assert all(t["agent_id"] == aid for t in tabs)
            assert set(tabs[0]) == {
                "id", "agent_id", "app_id", "tab_label", "params",
                "interface_chars", "is_persistent", "opened_at", "updated_at",
            }
            assert [t["tab_label"] for t in ctx.list_open_tabs(aid, max_tabs=1)] == ["A"]

            foreign = services["agent_mgr"].create_agent(name="foreign").agent_id
            assert ctx.list_open_tabs(foreign) == []
            assert ctx.get_app_config(foreign, APP) is None
            assert ctx.list_open_tabs("") == []

            bare = AppHandlerContext()
            assert bare.get_app_config(aid, APP) is None
            assert bare.list_open_tabs(aid) == []
        finally:
            stop_services(services)


def test_open_app_non_dict_params_still_stamps_owned_agent() -> None:
    """A list passed as params cannot dodge the trusted agent_id stamp."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            mgr = services["app_tab_mgr"]
            tab_id, _ = mgr.open_app(
                agent_id=aid, app_id=APP, tab_label="X", params=["bad"]
            )
            tabs = [r for r in mgr.list_open_apps(aid) if r.id == tab_id]
            assert len(tabs) == 1
            stored = json.loads(tabs[0].params) if tabs[0].params else {}
            assert stored == {"agent_id": aid}

            ctx = AppHandlerContext(app_tab_mgr=mgr)
            projected = [t for t in ctx.list_open_tabs(aid) if t["id"] == tab_id]
            assert projected and json.loads(projected[0]["params"]) == stored
        finally:
            stop_services(services)


def test_update_tab_params_recovers_from_corrupt_stored_json() -> None:
    """A corrupt params blob is replaced by the newly supplied keys."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            mgr = services["app_tab_mgr"]
            tab_id, _ = mgr.open_app(
                agent_id=aid, app_id=APP, params={"keep": "me"}
            )
            mgr._svc.execute(
                "UPDATE agent_open_apps SET params = ? WHERE id = ?",
                ("{not-json", tab_id),
            )
            mgr.update_tab_params(tab_id, {"added": 1}, agent_id=aid)
            row = next(r for r in mgr.list_open_apps(aid) if r.id == tab_id)
            assert json.loads(row.params) == {"added": 1}
        finally:
            stop_services(services)
