"""api_diff smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage for the api_diff app and drives the loop a human drives in
`python -m cli_service.server -s`: open -> execute (snapshot one tiny guarded
Python file, then diff it against a seeded baseline) -> observe the breaking
findings -> close. The fixture is an inline source file in a temp dir, so the
observation is offline and deterministic (AST only, no execution).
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

APP = "api_diff"
# A baseline from an older revision: one public symbol that is no longer in
# the current source, so the diff must report a high-risk removal.
BASELINE = {
    "symbols": {
        "removed_symbol": {
            "name": "removed_symbol", "file": "a.py", "kind": "constant", "sig": None,
        },
    },
    "exports": [],
    "files": 1,
}
SURFACE_STATE = json.dumps(BASELINE)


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
        src = work / "a.py"
        src.write_text("hello = 1\n")

        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": APP,
                "params": {"op": "snapshot", "path": str(src), "name": "baseline"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP

            snap = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": APP,
                "action": {"op": "snapshot", "path": str(src), "name": "baseline"},
            }), "execute")
            assert snap["success"] is True
            assert snap["op"] == "snapshot"
            assert snap["name"] == "baseline"
            assert snap["symbol_count"] >= 1
            assert isinstance(snap["surface_json"], str) and snap["surface_json"]
            assert snap["safe"] is True

            diffed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": APP,
                "action": {
                    "op": "diff",
                    "path": str(src),
                    "name": "baseline",
                    "surface_state": SURFACE_STATE,
                },
            }), "execute")
            assert diffed["success"] is True
            assert diffed["op"] == "diff"
            assert diffed["removed_count"] >= 1
            assert diffed["breaking_count"] >= 1
            assert diffed["safe"] is False
            assert isinstance(diffed["findings"], list) and diffed["findings"]
            assert any(f["change"] == "removed" for f in diffed["findings"])

            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)
