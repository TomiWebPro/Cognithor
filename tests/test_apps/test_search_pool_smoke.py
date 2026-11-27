"""search_pool smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage for the search_pool app and drives the loop a human drives in
`python -m cli_service.server -s`: open -> execute (pool two inline result
sets) -> observe the URL dedupe -> close. The sets are inline, so the
observation is offline and deterministic.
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

APP = "search_pool"
SETS = json.dumps([
    {"query": "alpha", "results": [
        {"title": "A", "url": "https://example.com/a?utm_source=x"},
        {"title": "B", "url": "https://example.com/b"},
    ]},
    {"query": "beta", "results": [
        {"title": "A dup", "url": "https://example.com/a/"},
    ]},
])
ACTION = {"op": "pool", "sets_json": SETS}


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
                "params": {"op": "pool"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP

            pooled = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": APP,
                "action": ACTION,
            }), "execute")
            assert pooled["success"] is True
            assert pooled["op"] == "pool"
            assert pooled["source_count"] == 2
            assert pooled["raw_count"] == 3
            assert pooled["duplicates"] == 1
            assert [s["url"] for s in pooled["sources"]] == [
                "https://example.com/a", "https://example.com/b",
            ]
            assert [q["query"] for q in pooled["per_query"]] == ["alpha", "beta"]
            assert len(pooled["source_rank_params"]["sources"]) == 2
            assert pooled["truncated"] is False

            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)
