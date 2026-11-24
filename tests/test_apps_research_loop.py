"""research_loop: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, run one intake step over a tiny question, and confirm the loop verdict
flows back through _dispatch exactly as a human would drive `python main.py -s`.

The open interface only shows the pending request ("Not executed yet"); the
control result appears on the execute result. Tests observe structure, not
wording.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_QUESTION = "What is the best framework and why?"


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
    assert check_manifest("research_loop") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "research_loop")

            # open a tab (protocol loop step) — observe status/app_id only; the
            # interface shows "Not executed yet" until execute runs.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "research_loop",
                "params": {"mode": "intake"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "research_loop"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "research_loop",
                "action": {"mode": "intake", "question": _QUESTION},
            }), "execute")
            assert executed["success"] is True
            assert executed["mode"] == "intake"
            assert executed["op"] == "run"
            assert executed["next_action"] in ("stop", "pivot", "fetch")
            assert executed["next_params"]
            assert isinstance(executed["rows"], list)
            assert isinstance(executed["counts"], dict)
            assert executed["counts"]["parts"] == 1
            assert executed["handoff"]
            assert executed["loop_state"]
            assert executed["truncated"] is False
        finally:
            stop_services(services)


def test_unknown_mode_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "research_loop")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "research_loop",
                "action": {"mode": "bogus", "question": _QUESTION},
            }), "execute")
            assert executed["success"] is False
            assert "Unknown mode" in executed["error"]
        finally:
            stop_services(services)
