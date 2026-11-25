"""change_brief: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, then assemble a real review packet through _dispatch exactly as a human
would drive `python main.py -s`. The open interface only shows the pending
request; the brief appears on execute, so assertions on it live there.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

APP = "change_brief"
EVIDENCE = {
    "op": "assemble",
    "name": "b1",
    "why": "Add foo",
    "diff_json": json.dumps([{"path": "lib.py", "added": 3, "removed": 0}]),
    "impact_json": json.dumps([{"symbol": "foo", "path": "lib.py", "callers": 2}]),
    "tests_json": json.dumps([{"name": "test_foo", "status": "pass"}]),
    "gates_json": json.dumps([
        {"name": "lint", "verdict": "pass"},
        {"name": "tests", "verdict": "pass"},
        {"name": "secret", "verdict": "pass"},
    ]),
}


def test_manifest_valid() -> None:
    assert check_manifest(APP) == []


def test_open_execute_and_matches() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)

            opened = result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": APP, "params": {"op": "assemble"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "action": EVIDENCE,
            }), "execute")
            assert executed["success"] is True
            assert executed["verdict"] == "ready_to_review"
            assert executed["change_count"] == 1
            assert "Summary: Add foo" in executed["brief"]
        finally:
            stop_services(services)


def test_no_evidence_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "assemble", "why": ""},
            }), "execute")
            assert executed["success"] is False
            assert "no evidence supplied" in executed["error"]
        finally:
            stop_services(services)
