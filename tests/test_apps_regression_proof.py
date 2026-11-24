"""regression_proof: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, score a tiny before/after pair (one fail -> pass), and confirm the
verified verdict flows back through _dispatch exactly as a human would drive
`python main.py -s`.

The open interface only shows the pending request ("Not executed yet"); the
verdict appears on the execute result. Tests observe structure, not wording.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_BEFORE = json.dumps([{"name": "test_a", "status": "fail"}])
_AFTER = json.dumps([{"name": "test_a", "status": "pass"}])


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
    assert check_manifest("regression_proof") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "regression_proof")

            # open a tab (protocol loop step) — observe status/app_id only; the
            # interface shows "Not executed yet" until execute runs.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "regression_proof",
                "params": {},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "regression_proof"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "regression_proof",
                "action": {
                    "op": "analyze",
                    "before_json": _BEFORE,
                    "after_json": _AFTER,
                },
            }), "execute")
            assert executed["success"] is True
            assert executed["op"] == "analyze"
            assert executed["verified"] is True
            assert executed["trustworthy"] is True
            assert executed["proven"] == ["test_a"]
            assert executed["regressions"] == []
            assert executed["counts"]["regression_proven"] == 1
            assert executed["counts"]["still_red"] == 0
            assert len(executed["rows"]) == 1
            assert executed["rows"][0]["verdict"] == "regression_proven"
            assert executed["change_scorecard_params"]
            assert executed["truncated"] is False
        finally:
            stop_services(services)


def test_unknown_op_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "regression_proof")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "regression_proof",
                "action": {"op": "bogus"},
            }), "execute")
            assert executed["success"] is False
            assert "unknown op" in executed["error"]
        finally:
            stop_services(services)
