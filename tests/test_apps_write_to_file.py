"""write_to_file: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real write, and confirm the result flows back through _dispatch
exactly as a human would drive `python main.py -s`.

Per the KNOWN BASELINE (test_apps_file_search.py): the open interface shows a
pre-execution placeholder, so open is asserted as status opened + app_id only,
and the write result is asserted only on the execute result.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("write_to_file") == []


def test_open_execute_and_writes() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        target = tmp / "out" / "note.txt"
        content = "hello from the agent\nsecond line\n"

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "write_to_file")

            # open a tab (protocol loop step) — open result is pre-execution
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "write_to_file",
                "params": {"filePath": str(target)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "write_to_file"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "write_to_file",
                "action": {"filePath": str(target), "content": content},
            }), "execute")
            assert executed["success"] is True
            assert executed["path"] == os.path.realpath(str(target))
            assert executed["bytes_written"] == len(content.encode("utf-8"))
            assert target.read_text(encoding="utf-8") == content
        finally:
            stop_services(services)


def test_directory_target_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = tmp / "work"
        work.mkdir()
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "write_to_file")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "write_to_file",
                "action": {"filePath": str(work), "content": "nope"},
            }), "execute")
            assert executed["success"] is False
            assert "error" in executed
        finally:
            stop_services(services)


def test_path_alias_and_missing_path_fail_fast() -> None:
    """E4d: `path` is accepted as a filePath alias; no path is an error."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        target = tmp / "alias-out.txt"
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "write_to_file")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "write_to_file",
                "action": {"path": str(target), "content": "via alias\n"},
            }), "execute")
            assert executed["success"] is True
            assert target.read_text(encoding="utf-8") == "via alias\n"

            missing = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "write_to_file",
                "action": {"content": "nowhere"},
            }), "execute")
            assert missing["success"] is False
            assert "filePath" in missing["error"]
            assert missing["path"] == ""
        finally:
            stop_services(services)
