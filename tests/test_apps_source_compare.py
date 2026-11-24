"""source_compare: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real two-source comparison over tiny inline texts, and confirm
the result flows back through _dispatch exactly as a human would drive
`python main.py -s`.

The open interface only shows the pending request; the aligned rows appear on
the execute result. Tests observe structure, not wording.
"""

from __future__ import annotations

import logging

import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_TEXT_A = "The growth rose to 12 percent in 2024. Revenue increased steadily."
_TEXT_B = "The growth rose to 12 percent in 2024. Revenue increased steadily."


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
    assert check_manifest("source_compare") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "source_compare")

            # open a tab (protocol loop step). The open interface only shows the
            # pending request; the aligned rows appear only after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "source_compare",
                "params": {"op": "compare", "text_a": _TEXT_A, "text_b": _TEXT_B},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "source_compare"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "source_compare",
                "action": {"op": "compare", "text_a": _TEXT_A, "text_b": _TEXT_B},
            }), "execute")
            assert executed["success"] is True
            assert executed["op"] == "compare"
            assert executed["agree_count"] >= 1
            assert executed["has_conflict"] is False
            assert isinstance(executed["rows"], list)
            assert executed["rows"]
            assert executed["rows"][0]["kind"] == "agree"
        finally:
            stop_services(services)


def test_missing_second_side_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "source_compare")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "source_compare",
                "action": {"op": "compare", "text_a": _TEXT_A},
            }), "execute")
            assert executed["success"] is False
            assert "text_b" in executed["error"]
        finally:
            stop_services(services)
