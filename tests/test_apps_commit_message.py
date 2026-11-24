"""commit_message: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, draft a message from a small unified diff (real execute), then observe a
clean no-diff error path. Results flow back through _dispatch exactly as a
human would drive `python main.py -s`.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_DIFF = (
    "diff --git a/apps/demo/handler.py b/apps/demo/handler.py\n"
    "--- a/apps/demo/handler.py\n"
    "+++ b/apps/demo/handler.py\n"
    "@@ -1,2 +1,3 @@\n"
    " def run():\n"
    "+    return 1\n"
    "     pass\n"
)


@pytest.fixture(autouse=True)
def _isolate_root_logging():
    """make_services attaches a DbLogHandler; do not leak it into a later test."""
    root = logging.getLogger()
    before = list(root.handlers)
    yield
    for handler in list(root.handlers):
        if handler not in before:
            root.removeHandler(handler)


def test_manifest_valid() -> None:
    assert check_manifest("commit_message") == []


def test_open_execute_and_matches() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "commit_message")

            # open a tab (protocol loop step): status + app_id only. The open
            # interface shows "Not executed yet"; results appear after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "commit_message",
                "tab_label": "commit smoke",
                "params": {"type_hint": "feat"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "commit_message"

            # real execute: draft a conventional-commit message from the diff.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "commit_message",
                "tab_label": "commit smoke",
                "action": {"text": _DIFF, "type_hint": "feat"},
            }), "execute")
            assert executed["success"] is True
            assert executed["type"] == "feat"
            assert executed["message"]
            assert executed["ready"] is True
            assert len(executed["files_changed"]) == 1
            assert "handler.py" in executed["message"]
        finally:
            stop_services(services)


def test_no_diff_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "commit_message")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "commit_message",
                "action": {"text": "this is not a unified diff"},
            }), "execute")
            assert executed["success"] is False
            assert "diff" in executed["error"]
        finally:
            stop_services(services)
