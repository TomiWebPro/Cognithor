"""terminal: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute an allowlisted echo, and read the structured result through
_dispatch exactly as a human drives the simulator.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("terminal") == []


def test_open_echo_and_allowlist_denial() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "terminal")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "terminal",
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "terminal"

            # real execute through the simulator path (allowlisted binary only)
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "terminal",
                "action": {"command": "echo hello"},
            }), "execute")
            assert executed["success"] is True
            assert executed["exit_code"] == 0
            assert "hello" in executed["stdout"]

            # clean error path: a non-allowlisted binary is refused by policy
            denied = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "terminal",
                "action": {"command": "rm -rf /"},
            }), "execute")
            assert denied["success"] is False
            assert denied["exit_code"] == -1
            assert denied["error"]
            assert denied["stdout"] == ""
        finally:
            stop_services(services)
