"""AppTabManager tab-ops smokes for methods the protocol-loop tests miss.

The existing tab smokes cover open -> execute -> close, clean close errors and
``_update_tabs`` targeting. This file closes the gap for the bulk-close helpers,
rejection of an app-emitted ``_open_tabs`` request for an uninstalled app, and
the ephemeral-vs-persistent ``interface_text`` storage contract (issue #075).

Per the testing rules these are state observations (which tabs survive, what
is stored in the DB), not assertions on rendered wording.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from log_service import DbLogHandler

APP_A = "list_directory"
APP_B = "read_from_file"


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


def _work_dir(tmp: Path) -> Path:
    work = tmp / "work"
    work.mkdir(exist_ok=True)
    (work / "a.txt").write_text("alpha")
    return work


def _tab_ids(mgr, agent_id: str, app_id: str | None = None) -> set[str]:
    return {
        t.id for t in mgr.list_open_apps(agent_id)
        if app_id is None or t.app_id == app_id
    }


def test_close_tabs_by_app_is_scoped_to_one_app() -> None:
    """Bulk-closing one app leaves other apps and every system tab intact."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = _work_dir(tmp)
        (work / "b.txt").write_text("beta")
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, APP_A)
            install_app(services, agent_id, APP_B)
            mgr = services["app_tab_mgr"]

            mgr.open_app(agent_id, APP_A, tab_label="A1", params={"path": str(work)})
            mgr.open_app(agent_id, APP_A, tab_label="A2", params={"path": str(work)})
            mgr.open_app(agent_id, APP_B, tab_label="B1", params={"path": str(work / "a.txt")})
            a_tabs, b_tabs = _tab_ids(mgr, agent_id, APP_A), _tab_ids(mgr, agent_id, APP_B)
            persistent = {t.id for t in mgr.list_open_apps(agent_id) if t.is_persistent}
            assert len(a_tabs) == 2 and len(b_tabs) == 1

            mgr.close_tabs_by_app(agent_id, APP_A)

            assert _tab_ids(mgr, agent_id, APP_A) == set()
            assert _tab_ids(mgr, agent_id, APP_B) == b_tabs
            assert persistent <= _tab_ids(mgr, agent_id)
        finally:
            stop_services(services)


def test_close_all_tabs_keeps_persistent_tabs() -> None:
    """close_all_tabs drops every ephemeral tab but no system tab."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = _work_dir(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, APP_A)
            mgr = services["app_tab_mgr"]
            # System tabs are seeded lazily on the first context build.
            mgr.get_agent_context(agent_id)
            persistent = {t.id for t in mgr.list_open_apps(agent_id) if t.is_persistent}
            assert persistent

            mgr.open_app(agent_id, APP_A, tab_label="A1", params={"path": str(work)})
            mgr.open_app(agent_id, APP_A, tab_label="A2", params={"path": str(work)})
            assert _tab_ids(mgr, agent_id, APP_A)

            mgr.close_all_tabs(agent_id)

            assert _tab_ids(mgr, agent_id) == persistent
        finally:
            stop_services(services)


def test_denied_app_emitted_open_is_skipped() -> None:
    """An _open_tabs request for an uninstalled app cannot abort the turn."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = _work_dir(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, APP_A)
            mgr = services["app_tab_mgr"]
            before = _tab_ids(mgr, agent_id)

            mgr.process_tab_operations({
                "_open_tabs": [
                    {"app_id": "file_search", "tab_label": "Denied",
                     "params": {"query": "x"}},
                    {"app_id": APP_A, "tab_label": "Allowed",
                     "params": {"path": str(work)}},
                ],
            }, agent_id)

            tabs = mgr.list_open_apps(agent_id)
            assert any(t.tab_label == "Allowed" for t in tabs)
            assert not any(t.tab_label == "Denied" for t in tabs)
            assert before <= _tab_ids(mgr, agent_id)
        finally:
            stop_services(services)


def test_ephemeral_interface_not_persistent_but_rendered() -> None:
    """Ephemeral tab text lives only in the render cache, not the DB row."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = _work_dir(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, APP_A)
            mgr = services["app_tab_mgr"]

            tab_id, _ = mgr.open_app(
                agent_id, APP_A, tab_label="Eph",
                params={"path": str(work)}, is_persistent=False,
            )
            record = mgr.get_open_app(tab_id, agent_id=agent_id)
            assert record is not None and not record.is_persistent
            assert record.interface_text is None

            # The text is still what the agent sees on the next context build.
            context = mgr.get_agent_context(agent_id)
            assert str(work) in context

            # A persistent/system tab keeps its durable rendered text.
            ptab_id, _ = mgr.open_app(
                agent_id, "__time__", is_persistent=True,
                params={"agent_id": agent_id},
            )
            precord = mgr.get_open_app(ptab_id, agent_id=agent_id)
            assert precord is not None
            assert precord.interface_text
        finally:
            stop_services(services)
