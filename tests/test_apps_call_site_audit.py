"""call_site_audit: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, then audit a real Python file's call sites through _dispatch exactly as a
human would drive `python main.py -s`. The open interface only shows the
pending request; findings appear on execute, so assertions on them live there.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

APP = "call_site_audit"
SOURCE = "from lib import foo\nfoo(1, 2)\nfoo(1)\n"


def test_manifest_valid() -> None:
    assert check_manifest(APP) == []


def test_open_execute_and_matches() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "use.py").write_text(SOURCE)

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, APP)

            opened = result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": APP, "params": {"op": "audit"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {
                    "func": "foo", "working_dir": str(tmp), "paths": "use.py",
                    "required_pos": 2, "keywords": ["a", "b"],
                },
            }), "execute")
            assert executed["success"] is True
            assert executed["func"] == "foo"
            assert executed["call_count"] == 2
            assert executed["unsafe_count"] == 1
            assert executed["findings"][0]["status"] == "missing_required"
        finally:
            stop_services(services)


def test_missing_func_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "action": {"func": ""},
            }), "execute")
            assert executed["success"] is False
            assert "func must be" in executed["error"]
        finally:
            stop_services(services)
