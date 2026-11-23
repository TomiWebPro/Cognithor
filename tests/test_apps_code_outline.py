"""code_outline: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, outline a tiny inline Python file, and confirm the symbol rows flow back
through _dispatch exactly as a human would drive `python main.py -s`.
"""

from __future__ import annotations

from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_SOURCE = """import os


def greet(name):
    return f"hi {name}"


class Box:
    def open(self):
        return 1
"""


def test_manifest_valid() -> None:
    assert check_manifest("code_outline") == []


def test_open_execute_and_outlines_symbols(tmp_path: Path) -> None:
    src = tmp_path / "sample.py"
    src.write_text(_SOURCE)

    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "code_outline")

        # open a tab (protocol loop step) — observe status/app_id only; the
        # interface shows "Not executed yet" until execute runs.
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "code_outline",
            "params": {"mode": "outline", "path": str(src)},
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "code_outline"

        # real execute through the simulator path
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "code_outline",
            "action": {"mode": "outline", "path": str(src)},
        }), "execute")
        assert executed["success"] is True
        assert executed["mode"] == "outline"
        symbols = executed["symbols"]
        assert all(s["file"] == "sample.py" for s in symbols)
        kinds = {s["kind"] for s in symbols}
        assert {"func", "class", "method"} <= kinds
        names = {s["name"] for s in symbols}
        assert {"greet", "Box", "Box.open"} <= names
    finally:
        stop_services(services)


def test_missing_path_fails_cleanly(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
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
