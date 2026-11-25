"""data_profile: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real profile, and confirm results flow back through _dispatch
exactly as a human would drive `python -m cli_service.server -s`. The open
interface only shows the pending request; the profile appears after execute.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

ROWS = '[{"id":"1","score":3},{"id":"","score":7}]'


@pytest.fixture(autouse=True)
def _isolate_root_logging():
    """make_services attaches a DbLogHandler per call; drop handlers added by
    this test so a later test cannot log into a deleted temp DB and recurse."""
    root = logging.getLogger()
    before = list(root.handlers)
    yield
    for handler in list(root.handlers):
        if handler not in before:
            root.removeHandler(handler)


def test_manifest_valid() -> None:
    assert check_manifest("data_profile") == []


def test_open_execute_and_profile() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "data_profile")

            # Open the tab (protocol loop step). Assert only the open contract;
            # the profile itself is not on the pre-execute interface.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "data_profile",
                "params": {"rows_json": ROWS, "key": "id"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "data_profile"

            # Real execute through the simulator path.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "data_profile",
                "action": {"rows_json": ROWS, "key": "id"},
            }), "execute")
            assert executed["success"] is True
            assert executed["row_count"] == 2
            assert executed["column_count"] == 2
            assert executed["key_stats"]["empty"] == 1
            assert any(i["code"] == "empty_key" for i in executed["issues"])
            assert executed["clean"] is False
        finally:
            stop_services(services)


def test_no_rows_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "data_profile")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "data_profile",
                "action": {"op": "profile"},
            }), "execute")
            assert executed["success"] is False
            assert "No rows to profile" in executed["error"]
        finally:
            stop_services(services)
