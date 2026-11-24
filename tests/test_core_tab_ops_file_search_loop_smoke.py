"""AppTabManager tab ops via the real simulator open/execute/close loop.

One smoke per app (agent.md Testing rules): the file_search manifest is valid,
one real open + execute flows through ``tests/app_check.py`` dispatch, and a
clean error path is observed. On top of that app loop this file pins the tab-op
branches owned by ``core/app/app_manager.py``:

* ``open`` returns only ``status``/``app_id`` — the interface is "Not executed
  yet" and matches appear only on the ``execute`` result (known baseline);
* ``close`` removes exactly the requested ephemeral tab and reports the id;
* closing an unknown tab / a persistent system tab fails cleanly.

Observations are stored tab rows and result state — never rendered wording.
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

APP = "file_search"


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


def test_open_execute_close_protocol_loop() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = tmp / "work"
        work.mkdir()
        (work / "alpha.py").write_text("print('hi')")
        (work / "beta.txt").write_text("plain text")
        (work / "sub").mkdir()
        (work / "sub" / "gamma.py").write_text("x = 1")

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, APP)

            # open: protocol step one. Only status + app_id are asserted; the
            # open interface is deliberately "Not executed yet" (baseline).
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": APP,
                "params": {"query": "*.py", "path": str(work)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP
            tab_id = opened["tab_id"]

            open_tabs = result_of(dispatch(services, agent_id, {
                "command": "tabs",
            }), "tabs")
            assert any(t["tab_id"] == tab_id and t["app_id"] == APP
                       for t in open_tabs)

            # execute: matches appear only here, never on the open result.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": APP,
                "action": {"query": "*.py", "path": str(work)},
            }), "execute")
            assert executed["success"] is True
            assert executed["match_count"] == 2
            assert sorted(m["name"] for m in executed["matches"]) == [
                "alpha.py", "gamma.py",
            ]

            # close: the ephemeral tab is removed and the id reported back.
            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": tab_id,
            }), "close")
            assert closed == {"tab_id": tab_id, "status": "closed"}
            open_tabs = result_of(dispatch(services, agent_id, {
                "command": "tabs",
            }), "tabs")
            assert all(t["tab_id"] != tab_id for t in open_tabs)
        finally:
            stop_services(services)


def test_clean_error_paths() -> None:
    """A missing query and a bad close target both fail without raising."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, APP)

            # clean execute error: required param missing.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": APP,
                "action": {"path": str(tmp)},
            }), "execute")
            assert executed["success"] is False
            assert isinstance(executed.get("error"), str)
            assert executed["error"]

            # clean close error: unknown tab id is reported in the close result.
            close_data = result_of(dispatch(services, agent_id, {
                "command": "close", "tab_id": "no-such-tab",
            }), "close")
            assert isinstance(close_data.get("error"), str)
            assert close_data["error"]

            # a persistent system tab cannot be closed through the manager.
            mgr = services["app_tab_mgr"]
            mgr.ensure_persistent_tabs(agent_id, show_context_window=True)
            cw = next(t for t in mgr.list_open_apps(agent_id)
                      if t.app_id == "__context_window__")
            with pytest.raises(ValueError):
                mgr.close_tab(cw.id, agent_id=agent_id)
        finally:
            stop_services(services)
