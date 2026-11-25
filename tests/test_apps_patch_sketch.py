"""patch_sketch: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, build a concrete fix-sketch from a diagnosis + inline source, and confirm
results flow back through _dispatch exactly as a human would drive
`python -m cli_service.server -s`. The open interface only shows the pending
request; the sketch appears after execute. The sketch is inert (no write/apply).
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

ACTION = {
    "exception_type": "IndexError",
    "focus": "src/foo.py:2 in bar",
    "function": "bar",
    "source": "def bar(xs):\n    return xs[3]\n    # done\n",
    "replacement": "    return xs[0] if xs else None",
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


def test_open_execute_and_build_sketch() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "patch_sketch")

            # Open the tab (protocol loop step). Assert only the open contract;
            # the sketch is not on the pre-execute interface.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "patch_sketch",
                "params": ACTION,
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "patch_sketch"

            # Real execute through the simulator path.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "patch_sketch",
                "action": ACTION,
            }), "execute")
            assert executed["success"] is True
            assert executed["ready"] is True
            assert executed["exception_type"] == "IndexError"
            assert executed["failing_line"] == "    return xs[3]"
            assert "+    return xs[0] if xs else None" in executed["sketch"]
            assert executed["patch_params"]
        finally:
            stop_services(services)


def test_no_source_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "patch_sketch")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "patch_sketch",
                "action": {"exception_type": "IndexError", "focus": "src/foo.py:2 in bar"},
            }), "execute")
            assert executed["success"] is False
            assert "no source" in executed["error"]
        finally:
            stop_services(services)
