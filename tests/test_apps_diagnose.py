"""diagnose: manifest validity + one real open/execute through the simulator.

One smoke per app (agent.md Testing rules): manifest check, install, open a tab,
run the ``report`` lens over a tiny inline pytest-style log, and confirm the
verdict flows back through _dispatch exactly as a human would drive
`python -m cli_service.server -s`.

The open result carries only status + app_id (the open interface shows the
pending request, "not executed yet"). The verdict belongs to execute and is
asserted there only. Structure is observed, not wording.
"""

from __future__ import annotations

import logging

from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_LOG = "1 failed, 1 passed\nFAILED test_a - assert 1 == 2\nPASSED test_b\n"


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


def test_open_execute_and_observe(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "diagnose")

        # Protocol loop: open returns only status + app_id. No verdict is
        # asserted here -- the open interface shows "not executed yet".
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "diagnose",
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "diagnose"

        # Real execute through the simulator path (the human simulation loop).
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "diagnose",
            "action": {"mode": "report", "text": _LOG},
        }), "execute")
        assert executed["success"] is True
        assert executed["mode"] == "report"
        assert executed["ok"] is False
        assert executed["counts"]["passed"] == 1
        assert executed["counts"]["failed"] == 1
        assert executed["failures"][0]["name"] == "test_a"
        assert isinstance(executed["cluster_params"], str) and executed["cluster_params"]
    finally:
        stop_services(services)


def test_unknown_mode_fails_cleanly(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "diagnose")
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "diagnose",
            "action": {"mode": "bogus"},
        }), "execute")
        assert executed["success"] is False
        assert "mode" in executed["error"]
    finally:
        stop_services(services)
