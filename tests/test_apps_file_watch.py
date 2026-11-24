"""file_watch: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real snapshot, compare against a changed tree, and confirm
results flow back through _dispatch exactly as a human would drive
`python main.py -s`.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("file_watch") == []


def test_open_execute_and_detects_changes() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = tmp / "watch"
        work.mkdir()
        (work / "a.txt").write_text("one")

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "file_watch")

            # open a tab (protocol loop step)
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "file_watch",
                "params": {"path": str(work)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "file_watch"

            # baseline snapshot through the simulator path
            first = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "file_watch",
                "action": {"path": str(work)},
            }), "execute")
            assert first["success"] is True
            assert "a.txt" in first["snapshot"]
            assert first["has_changes"] is False
            assert first["compared"] is False

            # change the tree, then compare against the previous snapshot
            (work / "b.txt").write_text("two")
            second = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "file_watch",
                "action": {"path": str(work), "previous_snapshot": first["snapshot"]},
            }), "execute")
            assert second["success"] is True
            assert second["has_changes"] is True
            assert second["compared"] is True
            assert "b.txt" in second["changes"]["added"]
        finally:
            stop_services(services)


def test_missing_path_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "file_watch")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "file_watch",
                "action": {"path": ""},
            }), "execute")
            assert executed["success"] is False
            assert "error" in executed
        finally:
            stop_services(services)