"""flaky_detector: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, classify test stability across runs, and confirm results flow back through
_dispatch exactly as a human would drive `python -m cli_service.server -s`.
The open interface only shows the pending request; classification is after execute.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

RUNS = [
    {"label": "r1", "observations": [{"name": "t_a", "status": "pass"}, {"name": "t_b", "status": "fail"}]},
    {"label": "r2", "observations": [{"name": "t_a", "status": "fail"}, {"name": "t_b", "status": "fail"}]},
]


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
    assert check_manifest("flaky_detector") == []


def test_open_execute_and_analyze() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "flaky_detector")

            # Open the tab (protocol loop step). Assert only the open contract;
            # the classification is not on the pre-execute interface.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "flaky_detector",
                "params": {"runs": RUNS},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "flaky_detector"

            # Real execute through the simulator path.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "flaky_detector",
                "action": {"runs": RUNS},
            }), "execute")
            assert executed["success"] is True
            assert executed["run_count"] == 2
            assert executed["test_count"] == 2
            assert executed["counts"]["new_fail"] == 1
            assert "t_b" in executed["deterministic_fail"]
            assert executed["trustworthy_run"] is False
        finally:
            stop_services(services)


def test_no_runs_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "flaky_detector")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "flaky_detector",
                "action": {"runs": []},
            }), "execute")
            assert executed["success"] is False
            assert "no runs" in executed["error"]
        finally:
            stop_services(services)
