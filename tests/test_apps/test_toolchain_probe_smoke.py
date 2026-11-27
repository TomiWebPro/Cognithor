"""toolchain_probe smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage and drives the loop a human drives in `python -m cli_service.server -s`:
open -> execute (probe an inline Makefile for canonical commands) -> observe the
command map -> close. The Makefile is an inline fixture, so the observation is
offline and deterministic.
"""

from __future__ import annotations

import json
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

APP = "toolchain_probe"
_MAKEFILE = """\
test:\n\tpytest -q
lint:\n\truff check .
typecheck:\n\tmypy .
build:\n\tpython -m build
"""
CONFIGS = json.dumps([{"path": "Makefile", "text": _MAKEFILE}])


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
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": APP,
                "params": {"op": "probe", "configs_json": CONFIGS},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP
            assert opened["tab_id"]

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": APP,
                "action": {"op": "probe", "configs_json": CONFIGS},
            }), "execute")
            assert executed["success"] is True
            assert executed["op"] == "probe"
            assert isinstance(executed["files_scanned"], list) and executed["files_scanned"]
            assert isinstance(executed["commands"], dict)
            assert "pytest" in executed["commands"]["test"]["command"]
            assert executed["clean"] is True
            assert "pytest" in executed["primary"]
            assert isinstance(executed["run_hint"], str) and executed["run_hint"]

            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)
