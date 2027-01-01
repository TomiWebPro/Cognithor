"""list_directory: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real listing, and confirm entries flow back through _dispatch
exactly as a human would drive `python main.py -s`.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("list_directory") == []


def test_open_execute_and_lists_entries() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = tmp / "work"
        work.mkdir()
        (work / "a.txt").write_text("a")
        (work / "b.py").write_text("b")
        (work / "sub").mkdir()

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "list_directory")

            # open a tab (protocol loop step)
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "list_directory",
                "params": {"path": str(work)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "list_directory"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "list_directory",
                "action": {"path": str(work)},
            }), "execute")
            assert executed["success"] is True
            names = {e["name"] for e in executed["entries"]}
            assert names == {"a.txt", "b.py", "sub"}
            assert executed["entry_count"] == 3
            assert executed["dir_count"] == 1
            assert executed["file_count"] == 2
            assert executed["path"] == str(work)
        finally:
            stop_services(services)


def test_missing_path_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "list_directory")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "list_directory",
                "action": {"path": str(tmp / "does-not-exist")},
            }), "execute")
            assert executed["success"] is False
            assert "error" in executed
        finally:
            stop_services(services)


def test_tab_display_and_persist_cap_cover_180_entries() -> None:
    """Q36: list_directory tab must show up to 200 entries instead of forcing 50-entry pagination."""
    from apps.list_directory.handler import _tab_params_for_result, generate_list_directory_interface
    entries = [{"name": f"item_{i:04d}.txt", "type": "file", "size": 10} for i in range(1, 181)]
    entries[178]["name"] = "item_0179_target.txt"
    result = {
        "success": True, "path": "/tmp/items", "entry_count": 180, "dir_count": 0, "file_count": 180,
        "returned_count": 180, "offset": 0, "limit": 5000, "truncated": False, "entries": entries,
    }
    tab_params = _tab_params_for_result({"path": "/tmp/items"}, result)
    assert "params_compacted" not in tab_params["result"]
    rendered = generate_list_directory_interface(tab_params)
    assert "item_0179_target.txt" in rendered