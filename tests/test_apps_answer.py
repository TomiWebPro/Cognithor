"""answer: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, run the seed stage over one supported cited claim (real execute), then
observe a clean unknown-stage error path. Results flow back through _dispatch
exactly as a human would drive `python main.py -s`.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_VERDICTS = json.dumps([{
    "name": "tabs-are-state",
    "claim": "Cognithor rebuilds the agent world from open tabs each turn",
    "verdict": "supported",
    "citations": [{"source": "https://example.org/tabs", "title": "Tab state"}],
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
    assert check_manifest("answer") == []


def test_open_execute_and_matches() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "answer")

            # open a tab (protocol loop step): status + app_id only. The open
            # interface shows "Not executed yet"; results appear after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "answer",
                "tab_label": "answer smoke",
                "params": {"stage": "seed"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "answer"

            # real execute: seed one supported cited claim into the registry.
            seeded = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "answer",
                "tab_label": "answer smoke",
                "action": {
                    "stage": "seed",
                    "title": "Smoke answer",
                    "verdicts_json": _VERDICTS,
                },
            }), "execute")
            assert seeded["success"] is True
            assert seeded["stage"] == "seed"
            assert seeded["included_count"] == 1
            assert seeded["source_count"] == 1
            # Only the review stage may release; seed never sets ready.
            assert seeded["ready"] is False
        finally:
            stop_services(services)


def test_unknown_stage_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "answer")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "answer",
                "action": {"stage": "bogus"},
            }), "execute")
            assert executed["success"] is False
            assert "stage" in executed["error"]
        finally:
            stop_services(services)
