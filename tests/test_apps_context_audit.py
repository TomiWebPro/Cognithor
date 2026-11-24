"""context_audit: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, audit an explicit tab set (real execute), then observe a clean unknown-op
error path. Results flow back through _dispatch exactly as a human would drive
`python main.py -s`.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_TABS = json.dumps([
    {"id": "t1", "label": "one", "app_id": "file_search", "chars": 1000, "updated_turn": 1},
    {"id": "t2", "label": "two", "app_id": "file_search", "chars": 12000, "updated_turn": 1},
    {"id": "t3", "label": "three", "app_id": "csv_table", "chars": 9000, "updated_turn": 9},
])


@pytest.fixture(autouse=True)
def _isolate_root_logging():
    """make_services attaches a DbLogHandler; do not leak it into a later test."""
    root = logging.getLogger()
    before = list(root.handlers)
    yield
    for handler in list(root.handlers):
        if handler not in before:
            root.removeHandler(handler)


def test_manifest_valid() -> None:
    assert check_manifest("context_audit") == []


def test_open_execute_and_matches() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "context_audit")

            # open a tab (protocol loop step): status + app_id only. The open
            # interface shows "Not executed yet"; results appear after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "context_audit",
                "tab_label": "context smoke",
                "params": {"op": "audit"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "context_audit"

            # real execute: audit three explicit tabs at turn 10.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "context_audit",
                "tab_label": "context smoke",
                "action": {
                    "op": "audit",
                    "tabs_json": _TABS,
                    "current_turn": 10,
                    "stale_turns": 3,
                    "oversized_chars": 8000,
                },
            }), "execute")
            assert executed["success"] is True
            assert executed["op"] == "audit"
            assert executed["tab_count"] == 3
            assert executed["total_chars"] == 22000
            assert executed["stale_count"] == 2
            assert executed["oversized_count"] == 2
            assert set(executed["close_list"]) == {"t1", "t2"}
        finally:
            stop_services(services)


def test_unknown_op_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "context_audit")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "context_audit",
                "action": {"op": "bogus", "tabs_json": _TABS},
            }), "execute")
            assert executed["success"] is False
            assert "op" in executed["error"]
        finally:
            stop_services(services)
