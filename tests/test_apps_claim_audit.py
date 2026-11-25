"""claim_audit: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, then run a real challenge audit through _dispatch exactly as a human
would drive `python main.py -s`. The open interface only shows the pending
request; the report appears on execute, so assertions on it live there.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

APP = "claim_audit"
CLAIMS = [{"name": "c1", "text": "sky is blue", "confidence": 0.9}]


def test_manifest_valid() -> None:
    assert check_manifest(APP) == []


def test_open_execute_and_matches() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)

            opened = result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": APP, "params": {"mode": "challenge"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"mode": "challenge", "claims_json": json.dumps(CLAIMS)},
            }), "execute")
            assert executed["success"] is True
            assert executed["mode"] == "challenge"
            assert executed["op"] == "run"
            assert executed["rows"]
        finally:
            stop_services(services)


def test_unknown_mode_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "action": {"mode": "bogus"},
            }), "execute")
            assert executed["success"] is False
            assert "Unknown mode" in executed["error"]
        finally:
            stop_services(services)
