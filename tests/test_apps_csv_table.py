"""csv_table: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a tab,
execute a real CSV preview, and confirm the result flows back through _dispatch
exactly as a human would drive `python main.py -s`. The CSV is a tiny inline
fixture built into tmp_path (no external files).
"""

from __future__ import annotations

from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("csv_table") == []


def test_open_execute_previews_csv(tmp_path: Path) -> None:
    csv_path = tmp_path / "people.csv"
    csv_path.write_text("name,role\nalice,dev\nbob,qa\n")

    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "csv_table")

        # open a tab (protocol loop step). The open interface only shows the
        # pending request; the preview appears on the execute result.
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "csv_table",
            "params": {"filePath": str(csv_path)},
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "csv_table"
        # KNOWN BASELINE: the open interface carries only tab metadata — no
        # execute results (columns/rows) leak here. Structural, not wording.
        assert set(opened) == {"app_id", "interface", "status", "tab_id"}

        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "csv_table",
            "action": {"filePath": str(csv_path)},
        }), "execute")
        assert executed["success"] is True
        assert executed["columns"] == ["name", "role"]
        assert executed["row_count"] == 2
        assert executed["rows"] == [["alice", "dev"], ["bob", "qa"]]
    finally:
        stop_services(services)


def test_missing_filepath_fails_cleanly(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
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
