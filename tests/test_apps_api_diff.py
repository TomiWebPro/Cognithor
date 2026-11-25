"""api_diff: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, then snapshot a real Python file through _dispatch exactly as a human
would drive `python main.py -s`. The open interface only shows the pending
request; the surface appears on execute, so assertions on it live there.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

APP = "api_diff"
SOURCE = "def foo(a, b=2):\n    return a + b\n\nX = 1\n__all__ = ['foo']\n"


def test_manifest_valid() -> None:
    assert check_manifest(APP) == []


def test_open_execute_and_matches() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        lib = tmp / "lib.py"
        lib.write_text(SOURCE)

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, APP)

            opened = result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": APP, "params": {"op": "snapshot"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"op": "snapshot", "path": str(lib)},
            }), "execute")
            assert executed["success"] is True
            assert executed["op"] == "snapshot"
            assert executed["symbol_count"] >= 1
            assert "foo" in executed["surface_json"]
        finally:
            stop_services(services)


def test_diff_without_baseline_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "action": {"op": "diff"},
            }), "execute")
            assert executed["success"] is False
            assert "no baseline snapshot" in executed["error"]
        finally:
            stop_services(services)
