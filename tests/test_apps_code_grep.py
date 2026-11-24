"""code_grep: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, run a real literal grep over a tiny inline file tree, and confirm results
flow back through _dispatch exactly as a human would drive `python main.py -s`.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("code_grep") == []


def test_open_and_execute() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        root = tmp / "src"
        root.mkdir()
        (root / "sample.py").write_text(
            "def first():\n"
            "    # TODO: handle this\n"
            "    return 1\n"
            "def second():\n"
            "    return 2  # TODO later\n"
        )
        (root / "notes.txt").write_text("no matches here\n")

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "code_grep")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "code_grep",
                "params": {"query": "TODO", "path": str(root)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "code_grep"

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "code_grep",
                "action": {
                    "query": "TODO",
                    "path": str(root),
                    "file_glob": "*.py",
                },
            }), "execute")
            assert executed["success"] is True
            assert executed["match_count"] == 2
            assert executed["files_scanned"] == 1
            assert [m["line"] for m in executed["matches"]] == [2, 5]
            assert all(m["path"] == "sample.py" for m in executed["matches"])
            assert all("TODO" in m["text"] for m in executed["matches"])
        finally:
            stop_services(services)


def test_empty_query_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "code_grep")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "code_grep",
                "action": {"path": str(tmp)},
            }), "execute")
            assert executed["success"] is False
            assert "query" in executed["error"]
        finally:
            stop_services(services)
