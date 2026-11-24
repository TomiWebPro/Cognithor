"""python_sandbox: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): open a tab, run a print-only
snippet through the restricted child interpreter, and confirm the result flows
back through _dispatch. The open interface only shows the pending request;
stdout is asserted on the execute result.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

SNIPPET = "print(sum(range(10)))"


def test_manifest_valid() -> None:
    assert check_manifest("python_sandbox") == []


def test_open_execute_print_only_snippet() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "python_sandbox")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "python_sandbox",
                "tab_label": "Calc",
                "params": {"code": SNIPPET},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "python_sandbox"

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "python_sandbox",
                "tab_label": "Calc",
                "action": {"code": SNIPPET, "confirm": True},
            }), "execute")
            assert executed["success"] is True
            assert executed["exit_code"] == 0
            assert "45" in executed["stdout"]
        finally:
            stop_services(services)


def test_execute_without_confirm_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "python_sandbox")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "python_sandbox",
                "action": {"code": SNIPPET},
            }), "execute")
            assert executed["success"] is False
            assert "confirm" in executed["error"]
        finally:
            stop_services(services)
