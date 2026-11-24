"""claim_audit: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, recompute a numeric claim from a tiny row set (real execute), then observe
a clean empty-input error path. Results flow back through _dispatch exactly as
a human would drive `python main.py -s`.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_ROWS = json.dumps([{"score": 10}, {"score": 20}])
_CLAIMS = json.dumps([{
    "id": "c1",
    "text": "the mean score is 15",
    "metric": "mean",
    "column": "score",
    "value": 15,
    "check": "eq",
}])


@pytest.fixture(autouse=True)
def _isolate_root_logging():
    """make_services attaches a DbLogHandler; do not leak it into a later test."""
    root = logging.getLogger()
    before = list(root.handlers)
    yield
    for handler in list(root.handlers):
        if handler not in before:
            root.removeHandler(handler)


def test_manifest_valid() -> None:
    assert check_manifest("claim_audit") == []


def test_open_execute_and_matches() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "claim_audit")

            # open a tab (protocol loop step): status + app_id only. The open
            # interface shows "Not executed yet"; results appear after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "claim_audit",
                "tab_label": "claim smoke",
                "params": {"mode": "recompute"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "claim_audit"

            # real execute: recompute the mean and confirm the numeric claim.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "claim_audit",
                "tab_label": "claim smoke",
                "action": {
                    "mode": "recompute",
                    "rows_json": _ROWS,
                    "claims_json": _CLAIMS,
                },
            }), "execute")
            assert executed["success"] is True
            assert executed["mode"] == "recompute"
            assert executed["claim_count"] == 1
            assert executed["confirmed"] == 1
            assert executed["clean"] is True
        finally:
            stop_services(services)


def test_empty_rows_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "claim_audit")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "claim_audit",
                "action": {
                    "mode": "recompute",
                    "rows_json": "[]",
                    "claims_json": _CLAIMS,
                },
            }), "execute")
            assert executed["success"] is False
            assert "rows" in executed["error"]
        finally:
            stop_services(services)
