"""terminal: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): open a tab, run an allowlisted echo
command, and confirm the result flows back through _dispatch. The open
interface only shows the pending request; stdout is asserted on the execute
result.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

COMMAND = "echo hello"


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
                "tab_label": "Shell",
                "params": {"command": COMMAND},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "terminal"

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "terminal",
                "tab_label": "Shell",
                "action": {"command": COMMAND},
            }), "execute")
            assert executed["success"] is True
            assert executed["exit_code"] == 0
            assert "hello" in executed["stdout"]
        finally:
            stop_services(services)


def test_non_allowlisted_binary_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "terminal")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "terminal",
                "action": {"command": "python --version"},
            }), "execute")
            assert executed["success"] is False
            assert "not allowed" in executed["error"]
        finally:
            stop_services(services)
