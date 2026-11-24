"""python_sandbox: manifest validity + one real snippet through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a tab,
execute a print-only snippet with confirm=true, and confirm the confirmation gate
fails cleanly — all through _dispatch exactly as a human drives
`python -m cli_service.server -s`.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("python_sandbox") == []


def test_print_execute_and_confirm_gate() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "python_sandbox")

            code = "print(sum(range(10)))"
            opened = result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": "python_sandbox",
                "tab_label": "Calc", "params": {"code": code},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "python_sandbox"

            # real print-only execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": "python_sandbox", "tab_label": "Calc",
                "action": {"code": code, "confirm": True},
            }), "execute")
            assert executed["success"] is True
            assert executed["exit_code"] == 0
            assert executed["stdout"].strip() == "45"

            # clean error path: execution is gated behind confirm=true
            denied = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": "python_sandbox",
                "action": {"code": "print(1+1)"},
            }), "execute")
            assert denied["success"] is False
            assert "confirm" in denied["error"]
        finally:
            stop_services(services)
