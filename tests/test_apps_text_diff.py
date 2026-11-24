"""text_diff: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real unified diff over two tiny inline texts, and confirm the
result flows back through _dispatch exactly as a human would drive
`python main.py -s`.

The open interface only shows the pending request; the diff appears on the
execute result. Tests observe structure, not wording.
"""

from __future__ import annotations

import logging

import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_A = "one\ntwo\n"
_B = "one\nthree\n"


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
    assert check_manifest("text_diff") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "text_diff")

            # open a tab (protocol loop step). The open interface only shows the
            # pending request; the diff appears only after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "text_diff",
                "params": {"a": _A, "b": _B, "a_label": "old", "b_label": "new"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "text_diff"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "text_diff",
                "action": {"a": _A, "b": _B, "a_label": "old", "b_label": "new"},
            }), "execute")
            assert executed["success"] is True
            assert executed["changed"] is True
            assert executed["lines_added"] == 1
            assert executed["lines_removed"] == 1
            assert executed["hunk_count"] == 1
            assert isinstance(executed["diff"], str) and executed["diff"]
        finally:
            stop_services(services)


def test_missing_both_sides_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "text_diff")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "text_diff",
                "action": {},
            }), "execute")
            assert executed["success"] is False
            assert "Both sides are required" in executed["error"]
        finally:
            stop_services(services)
