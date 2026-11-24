"""plan_rehearsal: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, run the readiness lens over a tiny inline step list whose only required
field is bound literally, and confirm the verdict flows back through _dispatch
exactly as a human would drive `python main.py -s`.

The open interface only shows the pending request ("Not executed yet"); the
readiness verdict appears on the execute result. Tests observe structure,
not wording.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_STEPS = [
    {"label": "s1", "app_id": "fetch_url", "params": {"url": "https://example.com"}, "needs": ["url"]},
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
    assert check_manifest("plan_rehearsal") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "plan_rehearsal")

            # open a tab (protocol loop step) — observe status/app_id only; the
            # interface shows "Not executed yet" until execute runs.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "plan_rehearsal",
                "params": {"mode": "readiness"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "plan_rehearsal"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "plan_rehearsal",
                "action": {"mode": "readiness", "steps": _STEPS},
            }), "execute")
            assert executed["success"] is True
            assert executed["mode"] == "readiness"
            assert executed["ready"] is True
            assert len(executed["rows"]) == 1
            assert executed["blocking_steps"] == []
            assert isinstance(executed["workflow_params"], str) and executed["workflow_params"]
            assert executed["truncated"] is False
        finally:
            stop_services(services)


def test_missing_steps_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "plan_rehearsal")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "plan_rehearsal",
                "action": {"mode": "readiness", "steps": ""},
            }), "execute")
            assert executed["success"] is False
            assert "steps" in executed["error"]
        finally:
            stop_services(services)
