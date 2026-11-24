"""terminal: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, run the allowlisted `echo` binary only, and confirm the result flows back
through _dispatch. The open result carries only status/app_id; output appears
on execute. No wording is asserted.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("terminal") == []


def test_open_execute_echo() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "terminal")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "terminal",
                "tab_label": "Shell",
                "params": {"command": "echo hello"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "terminal"

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "terminal",
                "tab_label": "Shell",
                "action": {"command": "echo hello", "timeout": 5000},
            }), "execute")
            assert executed["success"] is True
            assert executed["exit_code"] == 0
            assert "hello" in executed["stdout"]
        finally:
            stop_services(services)


def test_disallowed_command_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "terminal")
            # No chaining: the semicolon is rejected before any binary runs.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "terminal",
                "action": {"command": "echo hello; echo bye"},
            }), "execute")
            assert executed["success"] is False
            assert executed["exit_code"] == -1
            assert executed["stdout"] == ""
        finally:
            stop_services(services)
