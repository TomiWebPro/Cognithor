"""csv_table: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, preview a tiny inline CSV, and confirm the result flows back through
_dispatch exactly as a human would drive `python main.py -s`.
"""

from __future__ import annotations

from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_CSV = "name,role,city\nalice,eng,Paris\nbob,pm,Berlin\ncarol,eng,Rome\n"


def test_manifest_valid() -> None:
    assert check_manifest("csv_table") == []


def test_open_execute_and_previews_table(tmp_path: Path) -> None:
    csv = tmp_path / "people.csv"
    csv.write_text(_CSV)

    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "csv_table")

        # open a tab (protocol loop step) — observe status/app_id only; the
        # interface shows "Not executed yet" until execute runs.
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "csv_table",
            "params": {"filePath": str(csv)},
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "csv_table"

        # real execute through the simulator path
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "csv_table",
            "action": {"filePath": str(csv), "head": 10},
        }), "execute")
        assert executed["success"] is True
        assert executed["columns"] == ["name", "role", "city"]
        assert executed["row_count"] == 3
        assert executed["matched_count"] == 3
        assert executed["returned_count"] == 3
        assert executed["delimiter"] == ","
        assert executed["truncated"] is False
        assert executed["rows"] == [
            ["alice", "eng", "Paris"],
            ["bob", "pm", "Berlin"],
            ["carol", "eng", "Rome"],
        ]
    finally:
        stop_services(services)


def test_missing_file_fails_cleanly(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "csv_table")
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "csv_table",
            "action": {"filePath": str(tmp_path / "does-not-exist.csv")},
        }), "execute")
        assert executed["success"] is False
        assert "error" in executed
    finally:
        stop_services(services)
