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
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "terminal")

            # open a tab (protocol loop step). The open interface only shows
            # the pending request ("Not executed yet"); output appears after
            # execute. The label exercises the labeled-tab path too.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "terminal",
                "tab_label": "Shell",
                "params": {"command": "echo hello"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "terminal"

            # real execute through the simulator path (allowlisted binary only)
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "terminal",
                "tab_label": "Shell",
                "action": {"command": "echo hello", "timeout": 5000},
            }), "execute")
            assert executed["success"] is True
            assert executed["exit_code"] == 0
            assert executed["stdout"].strip() == "hello"
        finally:
            stop_services(services)


def test_disallowed_command_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "terminal")
            # clean error path: only allowlisted binaries may run
            result = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "terminal",
                "action": {"command": "rm -rf /"},
            }), "execute")
            assert result["success"] is False
            assert result["exit_code"] == -1
            assert "rm" in result["error"]
        finally:
            stop_services(services)
