"""launch_decision: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, score one acceptance criterion against an inline observation with the
``outcome`` lens, and confirm the decision flows back through _dispatch exactly
as a human would drive `python main.py -s`.

The open interface only shows the pending request ("Not executed yet"); the
decision appears on the execute result. Tests observe structure, not wording.
"""

from __future__ import annotations

import json
import logging

from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_GOAL = {
    "id": "g1",
    "text": "Ship v1",
    "criteria": [
        {"id": "c1", "check": {"source": "s1", "field": "ok", "op": "eq", "value": True}},
    ],
    "observations": {"s1": {"ok": True}},
}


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


def test_open_execute_and_observe(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "launch_decision")

        # open a tab (protocol loop step). The open interface only shows the
        # pending request; the decision appears only after execute.
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "launch_decision",
            "params": {"mode": "outcome"},
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "launch_decision"

        # real execute through the simulator path
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "launch_decision",
            "action": {"mode": "outcome", "goal_json": json.dumps(_GOAL)},
        }), "execute")
        assert executed["success"] is True
        assert executed["mode"] == "outcome"
        assert executed["done"] is True
        assert executed["score"] == "1/1"
        assert executed["counts"]["met"] == 1
        assert executed["rows"][0]["status"] == "met"
        assert isinstance(executed["next_hint"], str) and executed["next_hint"]
        assert isinstance(executed["state_json"], str) and executed["state_json"]
    finally:
        stop_services(services)


def test_unknown_mode_fails_cleanly(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "launch_decision")
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "launch_decision",
            "action": {"mode": "bogus"},
        }), "execute")
        assert executed["success"] is False
        assert "mode" in executed["error"]
    finally:
        stop_services(services)
