"""code_grep: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real content search over tiny inline source files, and confirm
the result flows back through _dispatch exactly as a human would drive
`python main.py -s`.

The open interface only shows the pending request ("Not executed yet"); the
match rows appear on the execute result. Tests observe structure, not wording.
"""

from __future__ import annotations

import logging

import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def _tiny_tree(path: Path) -> Path:
    (path / "alpha.py").write_text("needle_here = 1\nother = 2\n")
    (path / "beta.txt").write_text("nothing to see\n")
    return path


@pytest.fixture(autouse=True)
def _isolate_root_logging():
    """make_services attaches a DbLogHandler per call; drop handlers added by
    this test so a later test cannot log into a deleted temp DB and recurse."""
    root = logging.getLogger()
    before = list(root.handlers)
    yield
    for handler in list(root.handlers):
        if handler not in before:
            root.removeHandler(handler)


def test_manifest_valid() -> None:
    assert check_manifest("code_grep") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = _tiny_tree(Path(tmp))

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "code_grep")

            # open a tab (protocol loop step). The open interface only shows the
            # pending request; match rows appear only after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "code_grep",
                "params": {"query": "needle_here", "path": str(tmp), "file_glob": "*.py"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "code_grep"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "code_grep",
                "action": {"query": "needle_here", "path": str(tmp), "file_glob": "*.py"},
            }), "execute")
            assert executed["success"] is True
            assert executed["match_count"] == 1
            assert executed["files_scanned"] == 1
            assert len(executed["matches"]) == 1
            assert executed["matches"][0]["path"] == "alpha.py"
            assert executed["matches"][0]["line"] == 1
            assert isinstance(executed["matches"][0]["text"], str)
        finally:
            stop_services(services)


def test_missing_query_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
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
