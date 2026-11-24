"""search_pool: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, pool two result sets and confirm URL dedupe flows back through _dispatch
exactly as a human would drive `python main.py -s`.

The open interface only shows the pending request ("Not executed yet"); the
pooled sources appear on the execute result. Tests observe structure, not
wording.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_SETS = json.dumps([
    {"query": "alpha", "results": [
        {"title": "A", "url": "https://example.com/a?utm_source=x"},
        {"title": "B", "url": "https://example.com/b"},
    ]},
    {"query": "beta", "results": [
        {"title": "A dup", "url": "https://example.com/a/"},
    ]},
])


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
    assert check_manifest("search_pool") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "search_pool")

            # open a tab (protocol loop step) — observe status/app_id only; the
            # interface shows "Not executed yet" until execute runs.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "search_pool",
                "params": {"op": "pool"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "search_pool"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "search_pool",
                "action": {"op": "pool", "sets_json": _SETS},
            }), "execute")
            assert executed["success"] is True
            assert executed["op"] == "pool"
            assert executed["source_count"] == 2
            assert executed["raw_count"] == 3
            assert executed["duplicates"] == 1
            assert [s["url"] for s in executed["sources"]] == [
                "https://example.com/a", "https://example.com/b",
            ]
            assert [q["query"] for q in executed["per_query"]] == ["alpha", "beta"]
            assert len(executed["source_rank_params"]["sources"]) == 2
            assert executed["truncated"] is False
        finally:
            stop_services(services)


def test_unknown_op_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "search_pool")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "search_pool",
                "action": {"op": "bogus"},
            }), "execute")
            assert executed["success"] is False
            assert "unknown op" in executed["error"]
        finally:
            stop_services(services)
