"""read_from_file: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real read, and confirm the window flows back through _dispatch
exactly as a human would drive `python main.py -s`.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("read_from_file") == []


def test_open_execute_and_reads_window() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        target = tmp / "note.txt"
        content = "line one\nline two\n"
        target.write_text(content)

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "read_from_file")

            # open a tab (protocol loop step)
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "read_from_file",
                "params": {"filePath": str(target)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "read_from_file"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "read_from_file",
                "action": {"filePath": str(target)},
            }), "execute")
            assert executed["success"] is True
            assert "line one" in executed["content"]
            assert executed["line_count"] == 2
            assert executed["char_count"] == len(content)
            assert executed["truncated"] is False
            assert executed["path"] == str(target)
        finally:
            stop_services(services)


def test_missing_file_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "read_from_file")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "read_from_file",
                "action": {"filePath": str(tmp / "does-not-exist.txt")},
            }), "execute")
            assert executed["success"] is False
            assert "error" in executed
        finally:
            stop_services(services)


def test_path_alias_and_missing_path_fail_fast() -> None:
    """E4d: `path` (the sibling apps' key) is accepted; no path is an error.

    Before this, a model that generalized list_directory's schema sent
    {"path": ...}, the handler read filePath as "", and the read resolved to
    the process cwd ("Is a directory: <cwd>") - a misleading error it looped
    on for 10+ turns.
    """
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        target = tmp / "alias.txt"
        target.write_text("alias content\n", encoding="utf-8")
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "read_from_file")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "read_from_file",
                "action": {"path": str(target)},
            }), "execute")
            assert executed["success"] is True
            assert "alias content" in executed["content"]

            executed_snake = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "read_from_file",
                "action": {"file_path": str(target)},
            }), "execute")
            assert executed_snake["success"] is True
            assert "alias content" in executed_snake["content"]

            missing = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "read_from_file",
                "action": {},
            }), "execute")
            assert missing["success"] is False
            assert "filePath" in missing["error"]
            assert missing["path"] == ""
        finally:
            stop_services(services)