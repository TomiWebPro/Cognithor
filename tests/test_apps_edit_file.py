"""edit_file: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real edit, and confirm the result flows back through _dispatch
exactly as a human would drive `python main.py -s`.

Per the KNOWN BASELINE (test_apps_file_search.py): the open interface shows a
pre-execution placeholder, so open is asserted as status opened + app_id only,
and the edit result is asserted only on the execute result.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("edit_file") == []


def test_open_execute_and_edits() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        target = tmp / "note.txt"
        target.write_text("hello world\n", encoding="utf-8")

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "edit_file")

            # open a tab (protocol loop step) — open result is pre-execution
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "edit_file",
                "params": {"filePath": str(target)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "edit_file"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "edit_file",
                "action": {
                    "filePath": str(target),
                    "oldString": "world",
                    "newString": "Cognithor",
                },
            }), "execute")
            assert executed["success"] is True
            assert executed["path"] == os.path.realpath(str(target))
            assert executed["replacements"] == 1
            assert target.read_text(encoding="utf-8") == "hello Cognithor\n"
        finally:
            stop_services(services)


def test_missing_old_string_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        target = tmp / "note.txt"
        target.write_text("hello world\n", encoding="utf-8")

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "edit_file")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "edit_file",
                "action": {"filePath": str(target), "newString": "Cognithor"},
            }), "execute")
            assert executed["success"] is False
            assert "oldString" in executed["error"]
        finally:
            stop_services(services)
