"""test_selector: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real change-to-test mapping over tiny inline files, and confirm
the result flows back through _dispatch exactly as a human would drive
`python main.py -s`.

The open interface only shows the pending request ("Not executed yet"); the
candidate tests appear on the execute result. Tests observe structure, not
wording.
"""

from __future__ import annotations

import logging

import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_SOURCE = """\
def compute(x):
    return x + 1
"""
_TEST = """\
from mod import compute


def test_compute():
    assert compute(1) == 2
"""


def _tiny_tree(path: Path) -> Path:
    (path / "mod.py").write_text(_SOURCE)
    (path / "test_mod.py").write_text(_TEST)
    return path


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
    assert check_manifest("test_selector") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = _tiny_tree(Path(tmp))

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "test_selector")

            # open a tab (protocol loop step). The open interface only shows the
            # pending request; candidate tests appear only after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "test_selector",
                "params": {"op": "map", "paths": ["mod.py"], "working_dir": str(tmp)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "test_selector"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "test_selector",
                "action": {
                    "op": "map",
                    "paths": ["mod.py"],
                    "working_dir": str(tmp),
                },
            }), "execute")
            assert executed["success"] is True
            assert executed["op"] == "map"
            assert executed["source_count"] == 1
            assert executed["test_count"] == 1
            assert executed["test_paths"] == ["test_mod.py"]
            assert isinstance(executed["command_hint"], str) and executed["command_hint"]
            assert executed["unmapped_sources"] == []
        finally:
            stop_services(services)


def test_map_without_paths_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "test_selector")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "test_selector",
                "action": {"op": "map", "working_dir": str(tmp)},
            }), "execute")
            assert executed["success"] is False
            assert "paths" in executed["error"]
        finally:
            stop_services(services)
