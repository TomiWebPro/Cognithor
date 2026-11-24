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