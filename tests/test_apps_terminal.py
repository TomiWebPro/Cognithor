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

from app_check import (
    check_manifest,
    dispatch,
    install_app,
    make_services,
    result_of,
    stop_services,
)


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


def _set_config(services: dict, agent_id: str, app_id: str, config: dict) -> None:
    import json

    services["agent_app_mgr"].set_app_config(agent_id, app_id, json.dumps(config))


def _execute(services: dict, agent_id: str, command: str) -> dict:
    return result_of(dispatch(services, agent_id, {
        "command": "execute",
        "app_id": "terminal",
        "action": {"command": command, "timeout": 5000},
    }), "execute")


def test_safe_mode_still_denies_non_allowlisted_binary() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "terminal")
            executed = _execute(services, agent_id, "seq 1 3")
            assert executed["success"] is False
            assert "not allowed" in executed.get("error", "")
            assert executed["mode"] == "safe"
        finally:
            stop_services(services)


def test_extended_mode_allows_extra_binary() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "terminal")
            _set_config(services, agent_id, "terminal", {
                "mode": "extended",
                "extra_binaries": "seq",
            })
            executed = _execute(services, agent_id, "seq 1 3")
            assert executed["success"] is True
            assert executed["stdout"].split() == ["1", "2", "3"]
            assert executed["mode"] == "extended"
            assert executed["sandbox"] is True
        finally:
            stop_services(services)


def test_safe_mode_allowed_binaries_override() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "terminal")
            _set_config(services, agent_id, "terminal", {
                "mode": "safe",
                "allowed_binaries": "seq",
            })
            allowed = _execute(services, agent_id, "seq 2 4")
            assert allowed["success"] is True
            assert allowed["stdout"].split() == ["2", "3", "4"]
            # The built-in allowlist was replaced, so `ls` is now denied.
            denied = _execute(services, agent_id, "ls -1")
            assert denied["success"] is False
            assert "not allowed" in denied.get("error", "")
        finally:
            stop_services(services)


def test_unrestricted_mode_allows_shell_and_outside_paths() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "terminal")
            _set_config(services, agent_id, "terminal", {"mode": "unrestricted"})

            piped = _execute(services, agent_id, "echo one; echo two")
            assert piped["success"] is True
            assert piped["stdout"].splitlines() == ["one", "two"]
            assert piped["mode"] == "unrestricted"
            assert piped["shell"] is True
            assert piped["sandbox"] is False

            outside = _execute(services, agent_id, "cat /etc/passwd")
            assert outside["success"] is True
            assert "root:" in outside["stdout"]
        finally:
            stop_services(services)


def test_raw_commands_steer_to_dedicated_apps() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "terminal")

            cat = _execute(services, agent_id, "cat README.md")
            assert cat["success"] is True
            assert cat["preferred_app"] == "read_from_file"
            assert "read_from_file" in cat["hint"]

            ls = _execute(services, agent_id, "ls -1")
            assert ls["success"] is True
            assert ls["preferred_app"] == "list_directory"

            # A denied command still carries the steering hint for the right app.
            grep = _execute(services, agent_id, "grep -r MANIFEST apps")
            assert grep["success"] is False
            assert grep["preferred_app"] == "code_grep"
        finally:
            stop_services(services)
