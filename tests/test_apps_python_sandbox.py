"""python_sandbox: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute one print-only snippet in the restricted interpreter, and confirm
output flows back through _dispatch exactly as a human would drive
`python main.py -s`.

Per the KNOWN BASELINE (test_apps_file_search.py), open is asserted as status
opened + app_id only; real output is asserted on the execute result.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

# Quote-free snippet: the brace parser in the simulator/runner dispatch is
# brittle around nested quotes inside string values (see tests/sim_observe.py).
SNIPPET = "print(sum(range(10)))"


def test_manifest_valid() -> None:
    assert check_manifest("python_sandbox") == []


def test_open_execute_and_prints() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "python_sandbox")

            # open a tab (protocol loop step) — open result is pre-execution
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "python_sandbox",
                "params": {"code": SNIPPET},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "python_sandbox"

            # one print-only snippet through the simulator path (confirm gate)
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "python_sandbox",
                "action": {"code": SNIPPET, "confirm": True},
            }), "execute")
            assert executed["success"] is True
            assert executed["exit_code"] == 0
            assert "45" in executed["stdout"]
        finally:
            stop_services(services)


def test_missing_confirm_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "python_sandbox")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "python_sandbox",
                "action": {"code": SNIPPET},
            }), "execute")
            assert executed["success"] is False
            assert executed["error"]
        finally:
            stop_services(services)
