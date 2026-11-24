"""patch_sketch: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, build an inert diff sketch from a tiny inline diagnosis + source pair, and
confirm the sketch flows back through _dispatch exactly as a human would drive
`python main.py -s`.

The open interface only shows the pending request ("Not executed yet"); the
sketch appears on the execute result. Tests observe structure, not wording.
"""

from __future__ import annotations

import json
import logging

from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_SOURCE = "def compute(x):\n    return x + 1\n"
_DIAGNOSIS = {
    "exception_type": "TypeError",
    "focus": "mod.py:2 in compute",
    "function": "compute",
    "failing_line": 2,
}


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
    assert check_manifest("patch_sketch") == []


def test_open_execute_and_observe(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "patch_sketch")

        # open a tab (protocol loop step). The open interface only shows the
        # pending request; the sketch appears only after execute.
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "patch_sketch",
            "params": {"op": "build"},
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "patch_sketch"

        # real execute through the simulator path
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "patch_sketch",
            "action": {
                "op": "build",
                "diagnosis_json": json.dumps(_DIAGNOSIS),
                "source": _SOURCE,
            },
        }), "execute")
        assert executed["success"] is True
        assert executed["op"] == "build"
        assert executed["exception_type"] == "TypeError"
        assert executed["focus"] == "mod.py:2"
        assert executed["function"] == "compute"
        assert "return x + 1" in executed["failing_line"]
        assert "--- a/mod.py" in executed["sketch"]
        assert "TODO" in executed["sketch"]
        assert executed["hunks"]
        assert executed["ready"] is False
        assert isinstance(executed["concerns"], list)
        assert isinstance(executed["patch_params"], str) and executed["patch_params"]
    finally:
        stop_services(services)


def test_missing_source_fails_cleanly(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "patch_sketch")
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "patch_sketch",
            "action": {"op": "build", "focus": "mod.py:2"},
        }), "execute")
        assert executed["success"] is False
        assert "source" in executed["error"]
    finally:
        stop_services(services)
