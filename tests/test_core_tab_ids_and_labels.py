"""core/app/app_manager.py tab-ops smokes: tab ids, labels and the open loop.

The sibling tab-ops files cover protocol flow, system tabs, close scopes and
parity of denied opens. This file closes three uncovered mechanics:

* ``open_app`` assigns a distinct tab id to each tab (both directly and through
  the simulator dispatch path),
* a non-string ``tab_label`` supplied by the model is persisted as text,
* the open -> execute -> close protocol loop, including a clean error for an
  unknown close target, driven entirely through ``tests/app_check.py``.

Per agent.md we observe state (tab ids, labels, result status) — never wording.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services
from log_service import DbLogHandler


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


def _tab_ids(services: dict, agent_id: str, app_id: str | None = None) -> list[str]:
    return [
        t.id for t in services["app_tab_mgr"].list_open_apps(agent_id)
        if app_id is None or t.app_id == app_id
    ]


def test_open_app_assigns_distinct_tab_ids() -> None:
    """Two opens get different, well-formed ids that are both tracked as tabs."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            first, _ = mgr.open_app(agent_id, "__context_window__")
            second, _ = mgr.open_app(agent_id, "__context_window__")
            assert first != second
            for tab_id in (first, second):
                assert len(tab_id) == 6
                assert tab_id.isalnum() and tab_id.islower()
            assert set(_tab_ids(services, agent_id, "__context_window__")) >= {first, second}

            # The same guarantee holds through the human-simulation path.
            opened = [
                result_of(dispatch(services, agent_id, {
                    "command": "open", "app_id": "__context_window__",
                }), "open")["tab_id"]
                for _ in range(2)
            ]
            assert len(set(opened)) == 2
        finally:
            stop_services(services)


def test_nonstring_tab_label_is_coerced_to_empty() -> None:
    """Parity (#485): a model-supplied non-string tab_label opens with a
    coerced empty label instead of reaching the SQLite bind and aborting
    the turn with ProgrammingError. None (omitted) still stores as NULL."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "list_directory")
            opened = result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": "list_directory", "tab_label": 123,
            }), "open")
            assert opened["status"] == "opened"
            label = next(
                t.tab_label for t in services["app_tab_mgr"].list_open_apps(agent_id)
                if t.id == opened["tab_id"]
            )
            assert label == ""
        finally:
            stop_services(services)


def test_open_execute_close_protocol_loop_with_clean_error() -> None:
    """One app: valid manifest, real execute, close and a clean unknown-close error.

    Mirrors the file_search smoke discipline: open asserts only the handle
    (status + app_id); the real work is observed on the execute result.
    """
    assert check_manifest("list_directory") == []
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "list_directory")
            work = Path(tmp) / "work"
            work.mkdir()
            (work / "only.txt").write_text("x")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": "list_directory",
                "params": {"path": str(work)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "list_directory"
            tab_id = opened["tab_id"]
            assert tab_id in _tab_ids(services, agent_id, "list_directory")

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": "list_directory",
                "action": {"path": str(work)},
            }), "execute")
            assert executed["success"] is True
            assert [e["name"] for e in executed["entries"]] == ["only.txt"]

            closed = result_of(dispatch(services, agent_id, {
                "command": "close", "tab_id": tab_id,
            }), "close")
            assert closed["status"] == "closed"
            assert tab_id not in _tab_ids(services, agent_id, "list_directory")

            missing = result_of(dispatch(services, agent_id, {
                "command": "close", "tab_id": "no-such-tab",
            }), "close")
            assert "error" in missing
        finally:
            stop_services(services)
