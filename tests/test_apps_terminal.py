"""terminal: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, run the allowlisted `echo` command, and confirm results flow back through
_dispatch exactly as a human would drive `python -m cli_service.server -s`.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("terminal") == []


def test_open_execute_echo() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "terminal")

            # open a tab (protocol loop step). The open interface only shows
            # the pending request; output appears after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "terminal",
                "params": {"command": "echo hello"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "terminal"

            # real execute through the simulator path (allowlisted binary only)
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "terminal",
                "action": {"command": "echo hello", "timeout": 5000},
            }), "execute")
            assert executed["success"] is True
            assert executed["exit_code"] == 0
            assert executed["stdout"].strip() == "hello"
        finally:
            stop_services(services)


def test_disallowed_command_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "terminal")
            result = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "terminal",
                "action": {"command": "rm -rf /"},
            }), "execute")
            assert result["success"] is False
            assert result["exit_code"] == -1
            assert "error" in result
        finally:
            stop_services(services)
