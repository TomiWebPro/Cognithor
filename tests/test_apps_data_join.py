"""data_join: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, inner-join two named row-sets (real execute), then observe a clean
missing-set-names error path. Results flow back through _dispatch exactly as a
human would drive `python main.py -s`.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_SETS = {
    "left": [{"id": 1, "name": "alpha"}],
    "right": [{"id": 1, "qty": 5}],
}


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
    assert check_manifest("data_join") == []


def test_open_execute_and_matches() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "data_join")

            # open a tab (protocol loop step): status + app_id only. The open
            # interface shows "Not executed yet"; results appear after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "data_join",
                "tab_label": "join smoke",
                "params": {"op": "join"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "data_join"

            # real execute: inner-join two row-sets on the shared id key.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "data_join",
                "tab_label": "join smoke",
                "action": {
                    "op": "join",
                    "sets_state": _SETS,
                    "left": "left",
                    "right": "right",
                    "on": "id",
                    "how": "inner",
                },
            }), "execute")
            assert executed["success"] is True
            assert executed["op"] == "join"
            assert executed["row_count"] == 1
            assert "name" in executed["columns"] and "qty" in executed["columns"]
            assert executed["rows"][0]["name"] == "alpha"
            assert executed["rows"][0]["qty"] == 5
            assert executed["preview"]
        finally:
            stop_services(services)


def test_missing_set_names_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "data_join")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "data_join",
                "action": {"op": "join", "sets_state": _SETS},
            }), "execute")
            assert executed["success"] is False
            assert "left" in executed["error"]
        finally:
            stop_services(services)
