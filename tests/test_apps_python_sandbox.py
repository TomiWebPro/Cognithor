"""python_sandbox: manifest check + one real print-only snippet through dispatch.

One smoke per app (agent.md Testing rules): manifest validity, install, open a
tab, execute a deterministic print snippet behind the confirm gate, and confirm
the child-interpreter output flows back through _dispatch. Open only reports
status + app_id; output is asserted on the execute result.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

CODE = "print(6*7)"


def test_manifest_valid() -> None:
    assert check_manifest("python_sandbox") == []


def test_open_execute_print_snippet() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "python_sandbox")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "python_sandbox",
                "params": {"code": CODE},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "python_sandbox"

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "python_sandbox",
                "action": {"code": CODE, "confirm": True},
            }), "execute")
            assert executed["success"] is True
            assert executed["exit_code"] == 0
            assert executed["stdout"].strip() == "42"
        finally:
            stop_services(services)


def test_without_confirm_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "python_sandbox")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "python_sandbox",
                "action": {"code": CODE},
            }), "execute")
            assert executed["success"] is False
            assert executed.get("error")
        finally:
            stop_services(services)
