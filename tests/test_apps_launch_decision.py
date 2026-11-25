"""launch_decision: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, score an outcome goal against a captured snapshot, and confirm results flow
back through _dispatch exactly as a human would drive `python -m cli_service.server -s`.
The open interface only shows the pending request; the verdict appears after execute.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

GOAL = json.dumps({
    "text": "Ship the release",
    "criteria": [{"id": "c1", "check": {"field": "ready", "op": "eq", "value": True}}],
    "context": {"ready": True},
})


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
    assert check_manifest("launch_decision") == []


def test_open_execute_and_outcome() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "launch_decision")

            # Open the tab (protocol loop step). Assert only the open contract;
            # the decision is not on the pre-execute interface.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "launch_decision",
                "params": {"mode": "outcome", "goal_json": GOAL},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "launch_decision"

            # Real execute through the simulator path.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "launch_decision",
                "action": {"mode": "outcome", "goal_json": GOAL},
            }), "execute")
            assert executed["success"] is True
            assert executed["mode"] == "outcome"
            assert executed["done"] is True
            assert executed["score"] == "1/1"
            assert executed["counts"]["met"] == 1
            assert executed["next_hint"]
        finally:
            stop_services(services)


def test_no_goal_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "launch_decision")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "launch_decision",
                "action": {"mode": "outcome"},
            }), "execute")
            assert executed["success"] is False
            assert "No goal with criteria is set" in executed["error"]
        finally:
            stop_services(services)
