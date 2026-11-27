"""change_brief smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage for the change_brief app and drives the loop a human drives in
`python -m cli_service.server -s`: open -> execute (assemble a review packet
from a capped diff, impact, passing tests and passing gates) -> observe the
ready_to_review brief -> close. All evidence is inline JSON, so the observation
is offline and deterministic (no file/network/shell I/O).
"""

from __future__ import annotations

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

APP = "change_brief"
EVIDENCE = {
    "op": "assemble",
    "name": "b1",
    "why": "Add foo",
    "diff_json": '[{"path":"lib.py","added":3,"removed":0}]',
    "impact_json": '[{"symbol":"foo","path":"lib.py","callers":2}]',
    "tests_json": '[{"name":"test_foo","status":"pass"}]',
    "gates_json": '[{"name":"lint","verdict":"pass"},'
                  '{"name":"tests","verdict":"pass"},'
                  '{"name":"secret","verdict":"pass"}]',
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
    assert check_manifest(APP) == []


def test_open_execute_observe_close() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": APP,
                "params": {"op": "assemble"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP
            assert opened["tab_id"]

            assembled = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": APP,
                "action": EVIDENCE,
            }), "execute")
            assert assembled["success"] is True
            assert assembled["op"] == "assemble"
            assert assembled["name"] == "b1"
            assert assembled["verdict"] == "ready_to_review"
            assert assembled["change_count"] == 1
            assert assembled["test_count"] == 1
            assert assembled["gate_count"] == 3
            assert assembled["failed_count"] == 0
            assert assembled["untested_count"] == 0
            assert "Summary: Add foo" in assembled["brief"]
            assert "Verdict: ready_to_review" in assembled["brief"]
            assert assembled["commit_hint"]
            assert isinstance(assembled["scorecard_hint"], str) and assembled["scorecard_hint"]

            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)
