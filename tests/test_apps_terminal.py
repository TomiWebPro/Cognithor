"""terminal: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute one allowlisted echo (the jail permits echo/ls/pwd/cat/date/
whoami/uname only), and confirm output flows back through _dispatch exactly as
a human would drive `python main.py -s`.

Per the KNOWN BASELINE (test_apps_file_search.py): the open interface shows a
pre-execution placeholder, so open is asserted as status opened + app_id only,
and command output is asserted only on the execute result.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("terminal") == []


def test_open_execute_and_echo() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "terminal")

            # open a tab (protocol loop step) — open result is pre-execution
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "terminal",
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "terminal"
            assert "[terminal]" in opened["interface"]

            # one allowlisted echo through the simulator path (echo only)
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "terminal",
                "action": {"command": "echo hello from the agent", "timeout": 5000},
            }), "execute")
            assert executed["success"] is True
            assert executed["exit_code"] == 0
            assert "hello from the agent" in executed["stdout"]
        finally:
            stop_services(services)


def test_disallowed_binary_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "terminal")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "terminal",
                "action": {"command": "python3 -V"},
            }), "execute")
            assert executed["success"] is False
            assert executed["error"]
        finally:
            stop_services(services)