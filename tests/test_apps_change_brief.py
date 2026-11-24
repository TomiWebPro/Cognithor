"""change_brief: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, assemble a review brief from a small evidence packet (real execute), then
observe a clean no-evidence error path. Results flow back through _dispatch
exactly as a human would drive `python main.py -s`.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_EVIDENCE = {
    "why": "fix the smoke handler",
    "diff_json": json.dumps([{"path": "apps/demo/handler.py", "added": 2, "removed": 1}]),
    "impact_json": json.dumps([]),
    "tests_json": json.dumps([{"name": "test_handler", "status": "pass"}]),
    "gates_json": json.dumps([
        {"name": "lint", "verdict": "pass"},
        {"name": "tests", "verdict": "pass"},
        {"name": "secret", "verdict": "pass"},
    ]),
}


@pytest.fixture(autouse=True)
def _isolate_root_logging():
    """make_services attaches a DbLogHandler; do not leak it into a later test."""
    root = logging.getLogger()
    before = list(root.handlers)
    yield
    for handler in list(root.handlers):
        if handler not in before:
            root.removeHandler(handler)


def test_manifest_valid() -> None:
    assert check_manifest("change_brief") == []


def test_open_execute_and_matches() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "change_brief")

            # open a tab (protocol loop step): status + app_id only. The open
            # interface shows "Not executed yet"; results appear after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "change_brief",
                "tab_label": "brief smoke",
                "params": {"op": "assemble"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "change_brief"

            # real execute: assemble a brief from a complete evidence packet.
            action = {"op": "assemble", "name": "smoke"}
            action.update(_EVIDENCE)
            assembled = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "change_brief",
                "tab_label": "brief smoke",
                "action": action,
            }), "execute")
            assert assembled["success"] is True
            assert assembled["op"] == "assemble"
            assert assembled["verdict"] == "ready_to_review"
            assert assembled["change_count"] == 1
            assert assembled["gate_count"] == 3
            assert assembled["brief"]
        finally:
            stop_services(services)


def test_no_evidence_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "change_brief")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "change_brief",
                "action": {"op": "assemble"},
            }), "execute")
            assert executed["success"] is False
            assert "evidence" in executed["error"]
        finally:
            stop_services(services)
