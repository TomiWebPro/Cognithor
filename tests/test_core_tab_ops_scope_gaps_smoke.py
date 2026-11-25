"""Tab ops: app-emitted opens and owner-scoped writes/closes.

One smoke per app (agent.md Testing rules): the ``list_directory`` manifest is
valid, one real open + execute flows through ``tests/app_check.py`` dispatch
(the simulator path), and a clean failing execute is observed. On top of that
app loop this file pins the ``core/app/app_manager.py`` tab-op seams a sibling
does not hold: the ``_open_tabs`` funnel skips uninstalled apps,
``update_tab_params`` refuses a foreign tab id, and ``close_tabs_by_app`` only
touches the acting agent.

Observations are stored rows and result status/shape — never rendered wording.
The count returned by the bulk-close helpers is a non-strict xfail: the rows
are deleted but the helpers always report zero.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import (
    check_manifest, dispatch, install_app, make_services, result_of, stop_services,
)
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


def _app_tabs(services: dict, aid: str) -> list:
    return [t for t in services["app_tab_mgr"].list_open_apps(aid)
            if t.app_id == APP]


def _stored_params(services: dict, aid: str, tab_id: str) -> dict:
    record = services["app_tab_mgr"].get_open_app(tab_id, agent_id=aid)
    assert record is not None
    return json.loads(record.params)


def test_manifest_valid() -> None:
    assert check_manifest(APP) == []


def test_open_execute_and_clean_error_through_dispatch() -> None:
    """One real app loop: open handshake, real listing, clean failing execute."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = tmp / "work"
        work.mkdir()
        (work / "alpha.txt").write_text("a")

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, APP)

            # Open exposes only the handshake; listing data arrives on execute
            # (known baseline: the open interface shows "Not executed yet").
            opened = result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": APP,
                "params": {"path": str(work)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP
            assert "entries" not in opened

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"path": str(work)},
            }), "execute")
            assert executed["success"] is True
            assert [e["name"] for e in executed["entries"]] == ["alpha.txt"]

            failed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"path": str(work / "missing")},
            }), "execute")
            assert failed["success"] is False
            assert isinstance(failed.get("error"), str) and failed["error"]
        finally:
            stop_services(services)


def test_process_tab_operations_skips_uninstalled_app() -> None:
    """An app-emitted _open_tabs request only opens the installed, enabled app."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, APP)
            before = len(_app_tabs(services, agent_id))

            services["app_tab_mgr"].process_tab_operations({"_open_tabs": [
                {"app_id": APP, "tab_label": "Funnel",
                 "params": {"path": str(tmp)}},
                {"app_id": "no_such_app", "tab_label": "Rejected"},
            ]}, agent_id)

            opened = _app_tabs(services, agent_id)
            assert len(opened) == before + 1
            assert [t.tab_label for t in opened if t.tab_label == "Funnel"] == ["Funnel"]
            assert all(t.tab_label != "Rejected" for t in opened)
        finally:
            stop_services(services)


def test_update_tab_params_ignores_foreign_agent() -> None:
    """A foreign tab id cannot be rewritten through the owner-scoped path."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            tab_id, _ = services["app_tab_mgr"].open_app(
                agent_id, APP, tab_label="Owned", params={"path": "original"})
            other = services["agent_mgr"].create_agent(name="foreign").agent_id

            services["app_tab_mgr"].update_tab_params(
                tab_id, {"path": "forged"}, agent_id=other)

            assert _stored_params(services, agent_id, tab_id)["path"] == "original"
        finally:
            stop_services(services)


def test_bulk_close_is_owner_scoped() -> None:
    """Closing an app's tabs for one agent leaves another agent's tab intact."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            other = services["agent_mgr"].create_agent(name="holder").agent_id
            install_app(services, other, APP)
            services["app_tab_mgr"].open_app(agent_id, APP, tab_label="Mine")
            services["app_tab_mgr"].open_app(other, APP, tab_label="Theirs")

            services["app_tab_mgr"].close_tabs_by_app(agent_id, APP)

            assert _app_tabs(services, agent_id) == []
            assert len(_app_tabs(services, other)) == 1
        finally:
            stop_services(services)


@pytest.mark.xfail(
    strict=False,
    reason=("core/app/app_manager.py:755 and :770 report `changes` only when "
            "SecureDbService exposes it, which it never does, so the bulk "
            "close helpers delete the rows but always return 0"),
)
def test_bulk_close_reports_closed_count() -> None:
    """The bulk close result should equal the number of rows actually removed."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            services["app_tab_mgr"].open_app(agent_id, APP, tab_label="One")
            services["app_tab_mgr"].open_app(agent_id, APP, tab_label="Two")

            closed = services["app_tab_mgr"].close_tabs_by_app(agent_id, APP)

            assert closed == 2
            assert _app_tabs(services, agent_id) == []
        finally:
            stop_services(services)
