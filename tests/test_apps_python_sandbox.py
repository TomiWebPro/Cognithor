"""python_sandbox: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, run one print-only snippet with confirm=true, and confirm the confirmation
gate fails cleanly. All through tests/app_check.py's _dispatch path.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_SNIPPET = "print(sum(range(10)))"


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
                "tab_label": "Calc",
                "params": {"code": _SNIPPET},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "python_sandbox"

            # Real execute through the dispatch simulator path: print-only.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "python_sandbox",
                "tab_label": "Calc",
                "action": {"code": _SNIPPET, "confirm": True},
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
                "action": {"code": "print(1 + 1)"},
            }), "execute")
            assert executed["success"] is False
            assert executed["error"]
        finally:
            stop_services(services)
