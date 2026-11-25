"""terminal: manifest check + one real allowlisted echo through the simulator path.

One smoke per app (agent.md Testing rules): manifest validity, install, open a
tab, execute an allowlisted command, and confirm the result flows back through
_dispatch the same way a human driving `python -m cli_service.server -s` sees it.
The open interface only shows a pending request, so assertions on real output
live on the execute result, never on the open interface wording.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("terminal") == []


def test_open_execute_allowlisted_echo() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "terminal")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "terminal",
                "params": {"command": "echo hello"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "terminal"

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
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "terminal")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "terminal",
                "action": {"command": "rm -rf /"},
            }), "execute")
            assert executed["success"] is False
            assert executed.get("error")
            assert executed["exit_code"] == -1
        finally:
            stop_services(services)
