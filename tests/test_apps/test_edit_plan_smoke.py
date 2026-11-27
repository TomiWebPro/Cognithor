"""edit_plan smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage and drives the loop a human drives in `python -m cli_service.server -s`:
open -> execute (assemble a resumable change plan from an impact briefing) ->
observe the ordered steps and ready-to-paste handoffs -> close. The briefing is
an inline JSON fixture, so the observation is offline and deterministic (stdlib,
no I/O).
"""

from __future__ import annotations

import json
import logging
import sys
import tempfile
from pathlib import Path

# Tests in this sub-directory need the shared helpers on sys.path explicitly.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

from app_check import (  # noqa: E402
    check_manifest,
    dispatch,
    install_app,
    make_services,
    result_of,
    stop_services,
)

APP = "edit_plan"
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
    assert check_manifest(APP) == []


def test_open_execute_observe_close() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": APP,
                "params": {"op": "build", "target": "process_order", "impact_json": IMPACT},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP
            assert opened["tab_id"]

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": APP,
                "action": {"op": "build", "target": "process_order", "impact_json": IMPACT},
            }), "execute")
            assert executed["success"] is True
            assert executed["step_count"] == 5
            assert [s["id"] for s in executed["steps"]][:2] == ["read_def", "edit_def"]
            assert executed["next"]["id"] == "read_def"
            assert "apps/order.py" in executed["verify_params"]["paths"]

            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)
