"""field_extract: manifest validity + one real open/execute through the simulator.

One smoke per app (agent.md Testing rules): manifest check, install, open a tab,
pull labelled fields from a tiny inline passage, and confirm the wide row flows
back through _dispatch exactly as a human would drive
`python -m cli_service.server -s`.

The open result carries only status + app_id (the open interface shows the
pending request, "not executed yet"). The fields belong to execute and are
asserted there only. Structure is observed, not wording.
"""

from __future__ import annotations

import json
import logging

from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_TEXT = "Name: Alice Chen\nEmail: alice@example.com\nRole: Engineer"
_FIELDS = [
    {"name": "name", "label": "Name"},
    {"name": "email", "label": "Email"},
    {"name": "role", "label": "Role"},
]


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
    assert check_manifest("field_extract") == []


def test_open_execute_and_observe(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "field_extract")

        # Protocol loop: open returns only status + app_id. No fields are
        # asserted here -- the open interface shows "not executed yet".
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "field_extract",
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "field_extract"

        # Real execute through the simulator path (the human simulation loop).
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "field_extract",
            "action": {
                "op": "extract",
                "text": _TEXT,
                "fields_json": json.dumps(_FIELDS),
            },
        }), "execute")
        assert executed["success"] is True
        assert executed["op"] == "extract"
        assert executed["field_count"] == 3
        assert executed["row_count"] == 3
        assert executed["wide_row"]["name"] == "Alice Chen"
        assert executed["wide_row"]["email"] == "alice@example.com"
        assert executed["coverage"] == "3/3"
        assert executed["missing_fields"] == []
        assert isinstance(executed["csv_params"], str) and executed["csv_params"]
    finally:
        stop_services(services)


def test_missing_fields_fails_cleanly(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "field_extract")
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "field_extract",
            "action": {"op": "extract", "text": "some text"},
        }), "execute")
        assert executed["success"] is False
        assert "fields_json" in executed["error"]
    finally:
        stop_services(services)
