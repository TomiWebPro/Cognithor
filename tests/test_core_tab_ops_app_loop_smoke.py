"""Smoke: AppTabManager tab ops through a real simulator app loop.

One smoke per app (agent.md Testing rules): the ``list_directory`` manifest is
valid, one real open + execute flows through ``tests/app_check.py`` dispatch,
and clean error paths are observed. On top of that app loop this file pins the
``core/app/app_manager.py`` tab-op branches the department owns:

* ``open`` reports only ``status``/``app_id``/``tab_id`` — the open interface is
  "Not executed yet" and listing data appears only on ``execute`` (baseline);
* the ``tabs`` observation reflects an ephemeral tab being added and removed;
* unknown-app open, missing-path execute and unknown-tab close all fail cleanly.

Observations are stored tab/result state — never rendered wording. A sibling
covers the same protocol for ``file_search``; this file holds the same contract
for a different app so a regression in one app's tab plumbing is not masked.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import (
    check_manifest,
    dispatch,
    install_app,
    make_services,
    result_of,
    stop_services,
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


def test_manifest_valid() -> None:
    assert check_manifest(APP) == []


def test_open_execute_tabs_close_loop() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = tmp / "work"
        work.mkdir()
        (work / "alpha.txt").write_text("a")
        (work / "beta.md").write_text("b")

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, APP)

            # open: only the handshake is asserted; listing data is not present
            # until execute (known baseline).
            opened = result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": APP,
                "params": {"path": str(work)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP
            tab_id = opened["tab_id"]
            assert "entries" not in opened

            tabs = result_of(dispatch(services, agent_id, {"command": "tabs"}), "tabs")
            assert any(t["tab_id"] == tab_id and t["app_id"] == APP for t in tabs)

            # execute: the real listing data flows back here, never on open.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"path": str(work)},
            }), "execute")
            assert executed["success"] is True
            assert executed["entry_count"] == 2
            assert sorted(e["name"] for e in executed["entries"]) == [
                "alpha.txt", "beta.md",
            ]

            # close: exactly the requested ephemeral tab is removed.
            closed = result_of(dispatch(services, agent_id, {
                "command": "close", "tab_id": tab_id,
            }), "close")
            assert closed["status"] == "closed"
            assert closed["tab_id"] == tab_id
            tabs = result_of(dispatch(services, agent_id, {"command": "tabs"}), "tabs")
            assert all(t["tab_id"] != tab_id for t in tabs)
        finally:
            stop_services(services)


def test_clean_error_paths() -> None:
    """Unknown app, missing path and unknown tab each fail without raising."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)

            opened = result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": "no_such_app",
            }), "open")
            assert isinstance(opened.get("error"), str) and opened["error"]

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"path": str(Path(tmp) / "missing-dir")},
            }), "execute")
            assert executed["success"] is False
            assert isinstance(executed.get("error"), str) and executed["error"]

            closed = result_of(dispatch(services, agent_id, {
                "command": "close", "tab_id": "no-such-tab",
            }), "close")
            assert isinstance(closed.get("error"), str) and closed["error"]
        finally:
            stop_services(services)
