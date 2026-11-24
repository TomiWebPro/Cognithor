"""run_control: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, define a tiny budget, and confirm the control result flows back through
_dispatch exactly as a human would drive `python main.py -s`.

The open interface only shows the pending request ("Not executed yet"); the
budget verdict appears on the execute result. Tests observe structure, not
wording.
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
    assert check_manifest("run_control") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "run_control")

            # open a tab (protocol loop step) — observe status/app_id only; the
            # interface shows "Not executed yet" until execute runs.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "run_control",
                "params": {"mode": "budget"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "run_control"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "run_control",
                "action": {"mode": "budget", "op": "define", "run_id": "r1",
                           "goal": "tiny run", "limits_json": '{"step": 3}'},
            }), "execute")
            assert executed["success"] is True
            assert executed["mode"] == "budget"
            assert executed["op"] == "define"
            assert executed["verdict"] == "within"
            assert executed["within_budget"] is True
            assert executed["halted"] is False
            assert executed["limits"]["step"] == 3.0
            assert executed["used"]["step"] == 0.0
            assert executed["rows"] == []
            assert executed["truncated"] is False
            assert executed["state_json"]
        finally:
            stop_services(services)


def test_unknown_mode_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "run_control")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "run_control",
                "action": {"mode": "bogus"},
            }), "execute")
            assert executed["success"] is False
            assert "Unknown mode" in executed["error"]
        finally:
            stop_services(services)
