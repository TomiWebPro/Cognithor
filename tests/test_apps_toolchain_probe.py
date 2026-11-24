"""toolchain_probe: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real command discovery over an inline Makefile, and confirm the
result flows back through _dispatch exactly as a human would drive
`python main.py -s`.

The open interface only shows the pending request; the command map appears on
the execute result. Tests observe structure, not wording.
"""

from __future__ import annotations

import json
import logging

import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_MAKEFILE = """\
test:\n\tpytest -q
lint:\n\truff check .
typecheck:\n\tmypy .
build:\n\tpython -m build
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


def test_manifest_valid() -> None:
    assert check_manifest("toolchain_probe") == []


def test_open_execute_and_observe() -> None:
    configs = json.dumps([{"path": "Makefile", "text": _MAKEFILE}])
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "toolchain_probe")

            # open a tab (protocol loop step). The open interface only shows the
            # pending request; the command map appears only after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "toolchain_probe",
                "params": {"op": "probe", "configs_json": configs},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "toolchain_probe"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "toolchain_probe",
                "action": {"op": "probe", "configs_json": configs},
            }), "execute")
            assert executed["success"] is True
            assert executed["op"] == "probe"
            assert isinstance(executed["files_scanned"], list) and executed["files_scanned"]
            assert isinstance(executed["commands"], dict)
            assert "pytest" in executed["commands"]["test"]["command"]
            assert executed["clean"] is True
            assert "pytest" in executed["primary"]
            assert isinstance(executed["run_hint"], str) and executed["run_hint"]
        finally:
            stop_services(services)


def test_malformed_configs_json_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "toolchain_probe")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "toolchain_probe",
                "action": {"op": "probe", "configs_json": "not json"},
            }), "execute")
            assert executed["success"] is False
            assert "configs_json" in executed["error"]
        finally:
            stop_services(services)
