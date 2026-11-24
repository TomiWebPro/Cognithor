"""relevance_score: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, score a tiny candidate list against a goal, and confirm the ranked rows
and top pick flow back through _dispatch exactly as a human would drive
`python main.py -s`.

The open interface only shows the pending request ("Not executed yet"); the
ranked result appears on the execute result. Tests observe structure, not
wording.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_GOAL = "rust async runtime benchmarks"
_RESULTS = json.dumps([
    {
        "id": "r1",
        "title": "Tokio vs async-std benchmark",
        "snippet": "async runtime benchmarks in Rust",
        "url": "https://example.com/bench",
    },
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
    assert check_manifest("relevance_score") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "relevance_score")

            # open a tab (protocol loop step) — observe status/app_id only; the
            # interface shows "Not executed yet" until execute runs.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "relevance_score",
                "params": {},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "relevance_score"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "relevance_score",
                "action": {
                    "op": "score",
                    "goal": _GOAL,
                    "results_json": _RESULTS,
                },
            }), "execute")
            assert executed["success"] is True
            assert executed["op"] == "score"
            assert executed["goal"] == _GOAL
            assert executed["scored_count"] == 1
            assert executed["top_id"] == "r1"
            assert executed["top_score"] > 0
            assert len(executed["rows"]) == 1
            assert executed["rows"][0]["id"] == "r1"
            assert executed["low_count"] == 0
            assert "example.com/bench" in executed["fetch_params"]
            assert executed["truncated"] is False
        finally:
            stop_services(services)


def test_missing_goal_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "relevance_score")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "relevance_score",
                "action": {"op": "score", "results_json": _RESULTS},
            }), "execute")
            assert executed["success"] is False
            assert "goal" in executed["error"]
        finally:
            stop_services(services)
