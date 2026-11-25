"""field_extract: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, extract structured fields from text, and confirm results flow back through
_dispatch exactly as a human would drive `python -m cli_service.server -s`.
The open interface only shows the pending request; fields appear after execute.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

FIELDS = json.dumps([
    {"name": "name", "label": "Name"},
    {"name": "email", "label": "Email"},
    {"name": "city", "label": "City"},
])
TEXT = "Name: Alice\nEmail: alice@example.com\nCity: Paris"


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


def test_open_execute_and_extract() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "field_extract")

            # Open the tab (protocol loop step). Assert only the open contract;
            # extracted fields are not on the pre-execute interface.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "field_extract",
                "params": {"text": TEXT, "fields_json": FIELDS},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "field_extract"

            # Real execute through the simulator path.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "field_extract",
                "action": {"text": TEXT, "fields_json": FIELDS},
            }), "execute")
            assert executed["success"] is True
            assert executed["row_count"] == 3
            assert executed["coverage"] == "3/3"
            assert executed["wide_row"]["name"] == "Alice"
            assert executed["wide_row"]["email"] == "alice@example.com"
            assert executed["found_fields"] == ["name", "email", "city"]
        finally:
            stop_services(services)


def test_bad_fields_json_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "field_extract")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "field_extract",
                "action": {"text": TEXT, "fields_json": "not json"},
            }), "execute")
            assert executed["success"] is False
            assert "fields_json must be a valid JSON array" in executed["error"]
        finally:
            stop_services(services)
