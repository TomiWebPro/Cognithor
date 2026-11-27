"""test_selector smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage and drives the loop a human drives in `python -m cli_service.server -s`:
open -> execute (map one changed source to its candidate test) -> observe the
capped test rows and command hint -> close. The source/test files are tiny
inline fixtures in a temp dir, so the observation is offline and deterministic.
"""

from __future__ import annotations

import logging
import sys
import tempfile
from pathlib import Path

# Tests in this sub-directory need the shared helpers on sys.path explicitly.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

from app_check import (  # noqa: E402
    check_manifest,
    dispatch,
    install_app,
    make_services,
    result_of,
    stop_services,
)

APP = "test_selector"
_SOURCE = "def compute(x):\n    return x + 1\n"
_TEST = "from mod import compute\n\n\ndef test_compute():\n    assert compute(1) == 2\n"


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
    assert check_manifest(APP) == []


def test_open_execute_observe_close() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "work"
        work.mkdir()
        (work / "mod.py").write_text(_SOURCE)
        (work / "test_mod.py").write_text(_TEST)

        action = {"op": "map", "working_dir": str(work), "paths": ["mod.py"]}

        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": APP,
                "params": action,
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP
            assert opened["tab_id"]

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": APP,
                "action": action,
            }), "execute")
            assert executed["success"] is True
            assert executed["op"] == "map"
            assert executed["source_count"] == 1
            assert executed["test_count"] >= 1
            assert isinstance(executed["tests"], list) and executed["tests"]
            assert isinstance(executed["test_paths"], list) and executed["test_paths"]
            assert "test_mod.py" in executed["test_paths"]
            assert "pytest" in executed["command_hint"]
            assert executed["unmapped_sources"] == []

            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)
