"""run_compose: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, decompose a tiny goal into sub-goals/criteria, and confirm the control
result flows back through _dispatch exactly as a human would drive
`python main.py -s`.

The open interface only shows the pending request ("Not executed yet"); the
compose result appears on the execute result. Tests observe structure, not
wording.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_GOAL = "fetch sources, then save a report"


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
    assert check_manifest("run_compose") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "run_compose")

            # open a tab (protocol loop step) — observe status/app_id only; the
            # interface shows "Not executed yet" until execute runs.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "run_compose",
                "params": {"mode": "decompose"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "run_compose"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "run_compose",
                "action": {"mode": "decompose", "context": {"goal": _GOAL}},
            }), "execute")
            assert executed["success"] is True
            assert executed["mode"] == "decompose"
            assert executed["verdict"] == "ready"
            assert len(executed["subgoals"]) == 2
            assert len(executed["criteria"]) >= 1
            assert isinstance(executed["rows"], list)
            assert executed["next_params"]
            assert executed["state_json"]
            assert executed["truncated"] is False
        finally:
            stop_services(services)


def test_unknown_mode_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "run_compose")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "run_compose",
                "action": {"mode": "bogus", "context": {"goal": _GOAL}},
            }), "execute")
            assert executed["success"] is False
            assert "Unknown mode" in executed["error"]
        finally:
            stop_services(services)
