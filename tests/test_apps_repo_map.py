"""repo_map: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, map a tiny inline source file, and confirm the orientation map flows back
through _dispatch exactly as a human would drive `python main.py -s`.

The open interface only shows the pending request ("Not executed yet"); the
map appears on the execute result. Tests observe structure, not wording.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_SOURCE = '"""CLI entry point."""\n\ndef main():\n    pass\n\nif __name__ == "__main__":\n    main()\n'
_SOURCES = json.dumps([{"path": "pkg/cli.py", "text": _SOURCE}])


@pytest.fixture(autouse=True)
def _isolate_root_logging():
    """make_services attaches a DbLogHandler per call; drop handlers added by
    this test so a later test cannot log into a deleted temp DB and recurse."""
    root = logging.getLogger()
    before = list(root.handlers)
    yield
    for handler in list(root.handlers):
        if handler not in before:
            root.removeHandler(handler)


def test_manifest_valid() -> None:
    assert check_manifest("repo_map") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "repo_map")

            # open a tab (protocol loop step) — observe status/app_id only; the
            # interface shows "Not executed yet" until execute runs.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "repo_map",
                "params": {},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "repo_map"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "repo_map",
                "action": {"op": "map", "sources_json": _SOURCES},
            }), "execute")
            assert executed["success"] is True
            assert executed["op"] == "map"
            assert executed["root"] == "<inline>"
            assert executed["file_count"] == 1
            assert executed["module_count"] == 1
            assert executed["clean"] is True
            assert executed["entry_point_count"] >= 1
            assert len(executed["modules"]) == 1
            assert executed["modules"][0]["path"] == "pkg/cli.py"
            assert executed["modules"][0]["role"] == "cli"
            assert executed["outline_hint"]
            assert executed["read_hint"]
            assert executed["truncated"] is False
        finally:
            stop_services(services)


def test_unknown_op_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "repo_map")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "repo_map",
                "action": {"op": "bogus", "sources_json": _SOURCES},
            }), "execute")
            assert executed["success"] is False
            assert "unknown op" in executed["error"]
        finally:
            stop_services(services)
