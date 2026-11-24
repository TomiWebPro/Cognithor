"""query_reformer: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, reformulate a tiny inline dead-end query, and confirm the ranked rewrite
flows back through _dispatch exactly as a human would drive `python main.py -s`.

The open interface only shows the pending request ("Not executed yet"); the
rewrites appear on the execute result. Tests observe structure, not wording.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_DEADENDS = [{"query": "api errors", "reason": "no docs"}]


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
    assert check_manifest("query_reformer") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "query_reformer")

            # open a tab (protocol loop step) — observe status/app_id only; the
            # interface shows "Not executed yet" until execute runs.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "query_reformer",
                "params": {},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "query_reformer"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "query_reformer",
                "action": {"op": "reformulate", "deadends": _DEADENDS},
            }), "execute")
            assert executed["success"] is True
            assert executed["op"] == "reformulate"
            assert executed["error"] is None
            assert executed["input_count"] == 1
            assert len(executed["rows"]) == 1
            assert executed["rows"][0]["strategy"] == "synonym"
            assert executed["rows"][0]["query"] == "endpoint errors"
            assert executed["counts"]["synonym"] == 1
            assert executed["unrecoverable"] == []
            assert "endpoint errors" in executed["next_query_params"]
            assert executed["truncated"] is False
        finally:
            stop_services(services)


def test_unknown_op_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "query_reformer")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "query_reformer",
                "action": {"op": "bogus"},
            }), "execute")
            assert executed["success"] is False
            assert "Unknown op" in executed["error"]
        finally:
            stop_services(services)
