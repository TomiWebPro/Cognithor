"""csv_table: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, preview/filter a real CSV, and confirm results flow back through
_dispatch exactly as a human would drive `python main.py -s`.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_CSV = "name,role,active\nalice,admin,yes\nbob,viewer,no\ncarol,admin,yes\n"


def test_manifest_valid() -> None:
    assert check_manifest("csv_table") == []


def test_open_and_execute() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        csv = tmp / "people.csv"
        csv.write_text(_CSV)

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "csv_table")

            # open a tab (protocol loop step). Open only reports opened/app_id;
            # preview rows appear on the execute result, not here.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "csv_table",
                "params": {"filePath": str(csv)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "csv_table"

            # real read + filter through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "csv_table",
                "action": {
                    "filePath": str(csv),
                    "filterColumn": "role",
                    "filterValue": "admin",
                    "filterMode": "equals",
                },
            }), "execute")
            assert executed["success"] is True
            assert executed["columns"] == ["name", "role", "active"]
            assert executed["matched_count"] == 2
            assert executed["returned_count"] == 2
            assert executed["row_count"] == 3
            assert {row[1] for row in executed["rows"]} == {"admin"}
        finally:
            stop_services(services)


def test_missing_filepath_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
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
