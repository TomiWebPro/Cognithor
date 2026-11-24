"""csv_table: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real CSV preview with a filter, and confirm the result flows
back through _dispatch exactly as a human would drive `python main.py -s`.

The open interface only shows the pending request ("Not executed yet"); the
table preview appears on the execute result. Tests observe structure, not
wording.
"""

from __future__ import annotations

import logging

import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def _tiny_csv(path: Path) -> Path:
    path.write_text("name,role\nalice,dev\nbob,ops\nalice2,qa\n")
    return path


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
    assert check_manifest("csv_table") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        csv = _tiny_csv(tmp / "tiny.csv")

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "csv_table")

            # open a tab (protocol loop step). The open interface only shows the
            # pending request; the table preview appears only after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "csv_table",
                "params": {"filePath": str(csv)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "csv_table"

            # real execute through the simulator path, with a contains filter
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "csv_table",
                "action": {
                    "filePath": str(csv),
                    "filterColumn": "name",
                    "filterValue": "alice",
                    "filterMode": "contains",
                },
            }), "execute")
            assert executed["success"] is True
            assert executed["columns"] == ["name", "role"]
            assert executed["row_count"] == 3
            assert executed["matched_count"] == 2
            assert executed["returned_count"] == 2
            assert len(executed["rows"]) == 2
            assert executed["delimiter"] == ","
        finally:
            stop_services(services)


def test_missing_file_path_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "csv_table")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "csv_table",
                "action": {},
            }), "execute")
            assert executed["success"] is False
            assert "filePath" in executed["error"]
        finally:
            stop_services(services)
