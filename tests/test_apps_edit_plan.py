"""edit_plan: manifest validity + one real open/execute through the simulator.

One smoke per app (agent.md Testing rules): manifest check, install, open a tab,
build a change plan over a tiny inline change_impact briefing, and confirm the
ordered steps flow back through _dispatch exactly as a human would drive
`python -m cli_service.server -s`.

The open result carries only status + app_id (the open interface shows the
pending request, "not executed yet"). The plan belongs to execute and is
asserted there only. Structure is observed, not wording.
"""

from __future__ import annotations

import json
import logging

from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_IMPACT = {
    "definition": {"file": "mod.py", "line": 1},
    "refs": [{"file": "mod.py", "line": 5}],
    "tests": [{"file": "test_mod.py"}],
    "risk": "low",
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
    assert check_manifest("edit_plan") == []


def test_open_execute_and_observe(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "edit_plan")

        # Protocol loop: open returns only status + app_id. No plan data is
        # asserted here -- the open interface shows "not executed yet".
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "edit_plan",
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "edit_plan"

        # Real execute through the simulator path (the human simulation loop).
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "edit_plan",
            "action": {
                "op": "build",
                "target": "compute",
                "strategy": "signature",
                "impact_json": json.dumps(_IMPACT),
            },
        }), "execute")
        assert executed["success"] is True
        assert executed["op"] == "build"
        assert executed["target"] == "compute"
        assert executed["step_count"] >= 1
        assert executed["remaining"] == executed["step_count"]
        assert isinstance(executed["steps"], list)
        assert executed["next"]["id"] == executed["steps"][0]["id"]
        assert isinstance(executed["verify_params"], dict)
        assert executed["verify_params"]["paths"]
        assert isinstance(executed["overview"], str) and executed["overview"]
    finally:
        stop_services(services)


def test_missing_target_fails_cleanly(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "edit_plan")
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "edit_plan",
            "action": {"op": "build", "impact_json": "not-json"},
        }), "execute")
        assert executed["success"] is False
        assert "target" in executed["error"]
    finally:
        stop_services(services)
