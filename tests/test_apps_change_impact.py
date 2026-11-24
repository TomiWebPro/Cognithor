"""change_impact: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real blast-radius briefing over tiny inline Python files, and
confirm the result flows back through _dispatch exactly as a human would drive
`python main.py -s`.

The open interface only shows the pending request ("Not executed yet"); the
briefing appears on the execute result. Tests observe structure, not wording.
"""

from __future__ import annotations

import logging

import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_SOURCE = """\
def process_order(a, b=1):
    return a + b
"""
_TEST = """\
from mod import process_order


def test_process_order():
    assert process_order(1, 2) == 3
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
    assert check_manifest("change_impact") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = _tiny_tree(Path(tmp))

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "change_impact")

            # open a tab (protocol loop step). The open interface only shows the
            # pending request; the briefing appears only after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "change_impact",
                "params": {"target": "process_order", "paths": "mod.py,test_mod.py"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "change_impact"

            # real execute through the simulator path
            action = {
                "target": "process_order",
                "working_dir": str(tmp),
                "paths": "mod.py,test_mod.py",
            }
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "change_impact",
                "action": action,
            }), "execute")
            assert executed["success"] is True
            assert executed["target"] == "process_order"
            assert executed["files_parsed"] == 2
            assert executed["definition"]["file"] == "mod.py"
            assert executed["ref_count"] >= 1
            assert executed["test_count"] >= 1
            assert executed["risk"] in ("low", "medium", "high")
            assert isinstance(executed["audit_params"], dict)
        finally:
            stop_services(services)


def test_missing_target_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "change_impact")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "change_impact",
                "action": {"working_dir": str(tmp)},
            }), "execute")
            assert executed["success"] is False
            assert "target" in executed["error"]
        finally:
            stop_services(services)
