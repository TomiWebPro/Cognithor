"""test_scaffold: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real scaffold over one inline symbol, and confirm the result
flows back through _dispatch exactly as a human would drive `python main.py -s`.

The open interface only shows the pending request; the generated test code
appears on the execute result. Tests observe structure, not wording.
"""

from __future__ import annotations

import logging

import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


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
    assert check_manifest("test_scaffold") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "test_scaffold")

            # open a tab (protocol loop step). The open interface only shows the
            # pending request; the generated cases appear only after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "test_scaffold",
                "params": {"op": "scaffold", "symbol": "compute", "signature": "def compute(x)"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "test_scaffold"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "test_scaffold",
                "action": {
                    "op": "scaffold",
                    "symbol": "compute",
                    "signature": "def compute(x)",
                    "framework": "pytest",
                },
            }), "execute")
            assert executed["success"] is True
            assert executed["op"] == "scaffold"
            assert executed["framework"] == "pytest"
            assert executed["symbol_count"] == 1
            assert executed["case_count"] == 4
            assert isinstance(executed["cases"], list) and len(executed["cases"]) == 4
            assert isinstance(executed["test_code"], str) and executed["test_code"]
            assert isinstance(executed["write_params"], str) and executed["write_params"]
        finally:
            stop_services(services)


def test_missing_symbol_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "test_scaffold")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "test_scaffold",
                "action": {"op": "scaffold"},
            }), "execute")
            assert executed["success"] is False
            assert "symbol" in executed["error"]
        finally:
            stop_services(services)
