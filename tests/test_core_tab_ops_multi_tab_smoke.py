"""core/app/app_manager.py tab ops across a two-tab lifecycle.

Sibling tab smokes drive a single open -> execute -> close loop. This file
closes the multi-tab gap a human actually hits: two tabs of the same installed
app, execute targeted at one tab label, close the other by its tab id, and a
clean error when closing an unknown tab. Every step goes through the simulator
dispatch path (``tests/app_check.py`` helpers), so the tab rows observed are the
ones a human would see.

Per the file-search baseline, ``open`` is asserted for status + app_id/tab_id
only; the pending "Not executed yet" interface is not a result and the listing
is asserted solely on the ``execute`` result. Observations are stored tab rows
and result data — never rendered wording.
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


def _ephemeral_tabs(services: dict, agent_id: str) -> list[dict]:
    return [t for t in services["app_tab_mgr"].list_open_apps(agent_id)
            if not t.is_persistent]


def _open(services: dict, agent_id: str, label: str) -> dict:
    return result_of(dispatch(services, agent_id, {
        "command": "open", "app_id": APP, "tab_label": label,
        "params": {"path": str(services["_work"])},
    }), "open")


def _tabs(services: dict, agent_id: str) -> list[dict]:
    return result_of(dispatch(services, agent_id, {"command": "tabs"}), "tabs")


def test_two_tabs_execute_by_label_then_close_by_id() -> None:
    """Two app tabs are independent: execute one, close the other, keep system tabs."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = tmp / "work"
        work.mkdir()
        (work / "a.txt").write_text("alpha")
        (work / "b.txt").write_text("beta")

        services, agent_id = make_services(tmp)
        services["_work"] = work
        try:
            install_app(services, agent_id, APP)
            mgr = services["app_tab_mgr"]
            persistent_before = {t.id for t in mgr.list_open_apps(agent_id)
                                 if t.is_persistent}

            first = _open(services, agent_id, "A")
            second = _open(services, agent_id, "B")
            assert first["status"] == second["status"] == "opened"
            assert first["app_id"] == second["app_id"] == APP
            assert first["tab_id"] != second["tab_id"]

            listed = _tabs(services, agent_id)
            ephemeral = [t for t in listed if not t["is_persistent"]]
            assert {t["tab_label"] for t in ephemeral} == {"A", "B"}
            assert {t["tab_id"] for t in ephemeral} == {first["tab_id"], second["tab_id"]}

            # execute targets exactly the labelled tab; listing is on execute only.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "tab_label": "B",
                "action": {"path": str(work)},
            }), "execute")
            assert executed["success"] is True
            assert sorted(e["name"] for e in executed["entries"]) == ["a.txt", "b.txt"]

            closed = result_of(dispatch(services, agent_id, {
                "command": "close", "tab_id": first["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
            remaining = [t for t in _tabs(services, agent_id) if not t["is_persistent"]]
            assert [t["tab_id"] for t in remaining] == [second["tab_id"]]
            assert persistent_before <= {t.id for t in mgr.list_open_apps(agent_id)}
        finally:
            stop_services(services)


def test_close_unknown_tab_is_clean_error_and_no_state_change() -> None:
    """An unknown tab id reports an error and leaves both app tabs intact."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = tmp / "work"
        work.mkdir()
        services, agent_id = make_services(tmp)
        services["_work"] = work
        try:
            install_app(services, agent_id, APP)
            _open(services, agent_id, "keep-A")
            _open(services, agent_id, "keep-B")
            before = {t["tab_id"] for t in _tabs(services, agent_id)
                      if not t["is_persistent"]}

            result = result_of(dispatch(services, agent_id, {
                "command": "close", "tab_id": "no-such-tab",
            }), "close")
            assert "error" in result

            after = {t["tab_id"] for t in _tabs(services, agent_id)
                     if not t["is_persistent"]}
            assert after == before
        finally:
            stop_services(services)
