"""core/app/app_manager.py tab ops through one full simulator protocol loop.

The other tab-op files drive the manager directly; this one keeps a human in the
loop: open -> tabs -> context (see) -> execute -> close, all through
``_dispatch`` against a real installed app. It is the protocol-loop check from
agent.md's Testing rules, observed as tab state and result data only.

Per the file-search baseline, ``open`` is asserted for status + app_id only —
the pending "Not executed yet" interface is not a result and the listing is
asserted solely on the ``execute`` result. A clean close error is the error path.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, result_of, stop_services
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


def _ephemeral_tabs(services: dict, agent_id: str) -> list:
    return [
        t for t in services["app_tab_mgr"].list_open_apps(agent_id)
        if not t.is_persistent
    ]


def _context(services: dict, agent_id: str) -> str:
    results = dispatch(services, agent_id, {"command": "context"})
    contexts = [r["content"] for r in results if r.get("type") == "context"]
    assert contexts
    return contexts[0]


def test_open_tabs_see_execute_close_protocol_loop() -> None:
    """A real app survives the whole open/execute/see/close loop via dispatch."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = tmp / "work"
        work.mkdir()
        (work / "a.txt").write_text("alpha")
        (work / "b.txt").write_text("beta")

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, APP)
            mgr = services["app_tab_mgr"]

            # open: only status + app_id; matches/listings are not on this result.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": APP,
                "tab_label": "Listing", "params": {"path": str(work)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP
            assert len(_ephemeral_tabs(services, agent_id)) == 1

            # tabs: one non-persistent tab for the app we just opened.
            tabs = result_of(dispatch(services, agent_id, {"command": "tabs"}), "tabs")
            assert [t["app_id"] for t in tabs if not t["is_persistent"]] == [APP]
            tab_id = next(t["tab_id"] for t in tabs if not t["is_persistent"])

            # see: the requested path is present in the rebuilt world.
            assert str(work) in _context(services, agent_id)

            # execute: the listing appears only on this result, not on open.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"path": str(work)},
            }), "execute")
            assert executed["success"] is True
            assert sorted(e["name"] for e in executed["entries"]) == ["a.txt", "b.txt"]

            # close: the tab is gone, system tabs are untouched.
            persistent = {t.id for t in mgr.list_open_apps(agent_id) if t.is_persistent}
            closed = result_of(dispatch(services, agent_id, {
                "command": "close", "tab_id": tab_id,
            }), "close")
            assert closed["status"] == "closed"
            assert _ephemeral_tabs(services, agent_id) == []
            assert persistent <= {t.id for t in mgr.list_open_apps(agent_id)}
        finally:
            stop_services(services)


def test_close_unknown_tab_is_clean_error() -> None:
    """Closing a bogus tab_id surfaces an error and changes no tab state."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            _context(services, agent_id)  # seed persistent tabs before observing
            before = {t.id for t in _ephemeral_tabs(services, agent_id)}

            results = dispatch(services, agent_id, {
                "command": "close", "tab_id": "no-such-tab",
            })
            errors = [
                r["data"] for r in results
                if isinstance(r.get("data"), dict) and "error" in r["data"]
            ]
            assert errors
            assert {t.id for t in _ephemeral_tabs(services, agent_id)} == before
        finally:
            stop_services(services)
