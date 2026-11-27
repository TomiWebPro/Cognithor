"""relevance_score smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage for the relevance_score app and drives the loop a human drives in
`python -m cli_service.server -s`: open -> execute (score inline candidates
against a goal) -> observe (ranked rows) -> close. All candidates are inline,
so the observation is offline and deterministic.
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

APP = "relevance_score"
GOAL = "rust async runtime benchmarks"
CANDIDATES = [
    {
        "id": "r1",
        "title": "Tokio vs async-std rust runtime benchmark",
        "snippet": "Latency benchmark of rust async runtimes.",
        "url": "https://example.com/bench",
    },
    {"id": "r2", "title": "A simple bread recipe", "snippet": "Mix flour and water."},
]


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
                "params": {"goal": GOAL},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP

            scored = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": APP,
                "action": {
                    "goal": GOAL,
                    "results_json": json.dumps(CANDIDATES),
                    "query": "benchmark",
                },
            }), "execute")
            assert scored["success"] is True
            assert scored["scored_count"] == len(CANDIDATES)
            assert len(scored["rows"]) == len(CANDIDATES)
            assert scored["rows"][0]["score"] >= scored["rows"][-1]["score"]
            assert scored["top_id"] == "r1"
            assert scored["low_count"] >= 1

            fetch_params = json.loads(scored["fetch_params"])
            assert fetch_params["url"] == CANDIDATES[0]["url"]

            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)
