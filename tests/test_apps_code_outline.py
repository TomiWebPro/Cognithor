"""code_outline: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, outline a tiny inline Python file, and confirm results flow back through
_dispatch exactly as a human would drive `python main.py -s`.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_SOURCE = (
    "import os\n"
    "\n"
    "class Greeter:\n"
    "    def hello(self):\n"
    "        return 1\n"
    "\n"
    "def top(a, b=2):\n"
    "    return a + b\n"
)


def test_manifest_valid() -> None:
    assert check_manifest("code_outline") == []


def test_open_and_execute() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        py = tmp / "sample.py"
        py.write_text(_SOURCE)

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "code_outline")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "code_outline",
                "params": {"mode": "outline", "path": str(py)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "code_outline"

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "code_outline",
                "action": {"mode": "outline", "path": str(py)},
            }), "execute")
            assert executed["success"] is True
            assert executed["mode"] == "outline"
            names = {s["name"] for s in executed["symbols"]}
            assert {"Greeter", "Greeter.hello", "top"}.issubset(names)
            kinds = {s["kind"] for s in executed["symbols"]}
            assert {"class", "method", "func"}.issubset(kinds)
        finally:
            stop_services(services)


def test_missing_path_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "code_outline")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "code_outline",
                "action": {"mode": "outline"},
            }), "execute")
            assert executed["success"] is False
            assert "path" in executed["error"]
        finally:
            stop_services(services)
