"""terminal: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, run one allowlisted command, and confirm a clean policy error — all driven
through tests/app_check.py's _dispatch path, exactly as a human would type into
`python -m cli_service.server -s`.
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

            # Protocol loop: open returns only status + app_id (the open
            # interface shows "not executed yet"; output belongs to execute).
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "terminal",
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "terminal"

            # Real execute through the dispatch simulator path: allowlisted
            # echo only (no shell, no chaining, no path-prefixed binary).
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "terminal",
                "action": {"command": "echo smoke-ok", "timeout": 5000},
            }), "execute")
            assert executed["success"] is True
            assert executed["exit_code"] == 0
            assert "smoke-ok" in executed["stdout"]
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
                "action": {"command": "python -c 'print(1)'"},
            }), "execute")
            assert executed["success"] is False
            assert executed["error"]
        finally:
            stop_services(services)
