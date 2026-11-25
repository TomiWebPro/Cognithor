"""edit_plan: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, build a real change plan, and confirm results flow back through _dispatch
exactly as a human would drive `python -m cli_service.server -s`. The open
interface only shows the pending request; the plan appears after execute.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

IMPACT = json.dumps({
    "definition": {"file": "apps/order.py", "line": 12},
    "refs": [{"file": "apps/call.py", "line": 5}],
    "tests": [{"file": "tests/test_order.py", "line": 3}],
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
    assert check_manifest("edit_plan") == []


def test_open_execute_and_build_plan() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "edit_plan")

            # Open the tab (protocol loop step). Assert only the open contract;
            # the plan is not on the pre-execute interface.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "edit_plan",
                "params": {"op": "build", "target": "process_order", "impact_json": IMPACT},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "edit_plan"

            # Real execute through the simulator path.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "edit_plan",
                "action": {"op": "build", "target": "process_order", "impact_json": IMPACT},
            }), "execute")
            assert executed["success"] is True
            assert executed["step_count"] == 5
            assert [s["id"] for s in executed["steps"]][:2] == ["read_def", "edit_def"]
            assert executed["next"]["id"] == "read_def"
            assert "apps/order.py" in executed["verify_params"]["paths"]
        finally:
            stop_services(services)


def test_build_without_target_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "edit_plan")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "edit_plan",
                "action": {"op": "build"},
            }), "execute")
            assert executed["success"] is False
            assert "target must be a non-empty" in executed["error"]
        finally:
            stop_services(services)
