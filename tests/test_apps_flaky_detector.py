"""flaky_detector: manifest validity + one real open/execute through the simulator.

One smoke per app (agent.md Testing rules): manifest check, install, open a tab,
classify one test across three tiny inline runs, and confirm the stability report
flows back through _dispatch exactly as a human would drive
`python -m cli_service.server -s`.

The open result carries only status + app_id (the open interface shows the
pending request, "not executed yet"). The classification belongs to execute and
is asserted there only. Structure is observed, not wording.
"""

from __future__ import annotations

import logging

from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_RUNS = [
    {"label": "r1", "observations": [{"name": "test_a", "status": "pass"}]},
    {"label": "r2", "observations": [{"name": "test_a", "status": "fail"}]},
    {"label": "r3", "observations": [{"name": "test_a", "status": "pass"}]},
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


def test_open_execute_and_observe(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "flaky_detector")

        # Protocol loop: open returns only status + app_id. No report data is
        # asserted here -- the open interface shows "not executed yet".
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "flaky_detector",
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "flaky_detector"

        # Real execute through the simulator path (the human simulation loop).
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "flaky_detector",
            "action": {"op": "analyze", "runs": _RUNS},
        }), "execute")
        assert executed["success"] is True
        assert executed["op"] == "analyze"
        assert executed["run_count"] == 3
        assert executed["test_count"] == 1
        assert executed["partial"] is False
        assert executed["counts"]["flaky"] == 1
        assert executed["flaky"] == ["test_a"]
        assert executed["trustworthy_run"] is False
        assert isinstance(executed["rerun_hint"], str) and executed["rerun_hint"]
    finally:
        stop_services(services)


def test_empty_runs_fails_cleanly(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "flaky_detector")
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "flaky_detector",
            "action": {"op": "analyze", "runs": []},
        }), "execute")
        assert executed["success"] is False
        assert "runs" in executed["error"]
    finally:
        stop_services(services)
