"""diagnose: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, run one diagnosis mode, and confirm results flow back through _dispatch
exactly as a human would drive `python -m cli_service.server -s`. The open
interface only shows the pending request; the report appears after execute.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

LOG = "2 passed\n1 failed\nFAILED tests/test_a.py - boom\n"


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
    assert check_manifest("diagnose") == []


def test_open_execute_and_report() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "diagnose")

            # Open the tab (protocol loop step). Assert only the open contract;
            # the report is not on the pre-execute interface.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "diagnose",
                "params": {"mode": "report", "text": LOG},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "diagnose"

            # Real execute through the simulator path.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "diagnose",
                "action": {"mode": "report", "text": LOG},
            }), "execute")
            assert executed["success"] is True
            assert executed["mode"] == "report"
            assert executed["counts"]["passed"] == 2
            assert executed["counts"]["failed"] == 1
            assert any(f["name"] == "tests/test_a.py" for f in executed["failures"])
        finally:
            stop_services(services)


def test_no_input_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "diagnose")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "diagnose",
                "action": {"mode": "report"},
            }), "execute")
            assert executed["success"] is False
            assert "no input" in executed["error"]
        finally:
            stop_services(services)
