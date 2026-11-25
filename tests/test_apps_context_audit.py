"""context_audit: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, then audit an explicit tab set through _dispatch exactly as a human would
drive `python main.py -s`. The open interface only shows the pending request;
the report appears on execute, so assertions on it live there.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

APP = "context_audit"
TABS = [
    {"id": "t1", "label": "Old", "chars": 200, "updated_turn": 1, "executed": True},
    {"id": "t2", "label": "Fresh", "chars": 100, "updated_turn": 5, "executed": True},
]


def test_manifest_valid() -> None:
    assert check_manifest(APP) == []


def test_open_execute_and_matches() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)

            opened = result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": APP, "params": {"op": "audit"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"tabs_json": json.dumps(TABS), "current_turn": 5},
            }), "execute")
            assert executed["success"] is True
            assert executed["tab_count"] == 2
            assert executed["stale_count"] == 1
            assert executed["close_list"] == ["t1"]
        finally:
            stop_services(services)


def test_malformed_tabs_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "action": {"tabs_json": "{bad"},
            }), "execute")
            assert executed["success"] is False
            assert "tabs_json must be a JSON array" in executed["error"]
        finally:
            stop_services(services)
