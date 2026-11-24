"""terminal: manifest validity + one real allowlisted command via the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a tab,
execute an allowlisted echo, and confirm a non-allowlisted binary is rejected
cleanly — all through _dispatch exactly as a human drives
`python -m cli_service.server -s`.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("terminal") == []


def test_echo_execute_and_allowlist_denial() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "terminal")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": "terminal", "params": {},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "terminal"

            # real allowlisted execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": "terminal",
                "action": {"command": "echo hello", "timeout": 5000},
            }), "execute")
            assert executed["success"] is True
            assert executed["exit_code"] == 0
            assert "hello" in executed["stdout"]

            # clean error path: only allowlisted binaries may run
            denied = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": "terminal",
                "action": {"command": "rm -rf /tmp"},
            }), "execute")
            assert denied["success"] is False
            assert denied["exit_code"] == -1
            assert "not allowed" in denied["error"]
        finally:
            stop_services(services)
