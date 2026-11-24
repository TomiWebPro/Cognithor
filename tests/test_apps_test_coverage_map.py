"""test_coverage_map: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real coverage map over tiny inline source/test files, and
confirm the result flows back through _dispatch exactly as a human would drive
`python main.py -s`.

The open interface only shows the pending request; the coverage rows appear on
the execute result. Tests observe structure, not wording.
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


def _tiny_tree(path: Path) -> tuple[Path, Path]:
    source = path / "mod.py"
    test = path / "test_mod.py"
    source.write_text(_SOURCE)
    test.write_text(_TEST)
    return source, test


def test_manifest_valid() -> None:
    assert check_manifest("test_coverage_map") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        source, test = _tiny_tree(Path(tmp))
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "test_coverage_map")

            # open a tab (protocol loop step). The open interface only shows the
            # pending request; the coverage rows appear only after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "test_coverage_map",
                "params": {"source_paths": str(source), "test_paths": str(test)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "test_coverage_map"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "test_coverage_map",
                "action": {"source_paths": str(source), "test_paths": str(test)},
            }), "execute")
            assert executed["success"] is True
            assert executed["source_files"] == 1
            assert executed["test_files"] == 1
            assert executed["symbol_count"] >= 1
            assert isinstance(executed["coverage_pct"], int)
            assert 0 <= executed["coverage_pct"] <= 100
            assert isinstance(executed["covered"], list)
            assert isinstance(executed["untested"], list)
            assert isinstance(executed["scaffold_params"], dict)
        finally:
            stop_services(services)


def test_missing_source_file_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "test_coverage_map")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "test_coverage_map",
                "action": {
                    "source_paths": str(Path(tmp) / "missing.py"),
                    "test_paths": str(Path(tmp) / "no_tests.py"),
                },
            }), "execute")
            assert executed["success"] is False
            assert "no source Python files" in executed["error"]
        finally:
            stop_services(services)
