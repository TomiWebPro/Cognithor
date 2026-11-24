"""plan_validate: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real shape validation over a tiny inline step list, and confirm
the result flows back through _dispatch exactly as a human would drive
`python main.py -s`.

The open interface only shows the pending request ("Not executed yet"); the
verdict appears on the execute result. Tests observe structure, not wording.
"""

from __future__ import annotations

import logging

import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_STEPS = [
    {"app_id": "file_search", "tab_label": "s1", "params": {"query": "TODO"}},
    {"app_id": "csv_table", "tab_label": "s2", "params": {"filePath": "{{s1.hits}}"}},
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
    assert check_manifest("plan_validate") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "plan_validate")

            # open a tab (protocol loop step). The open interface only shows the
            # pending request; the verdict appears only after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "plan_validate",
                "params": {"mode": "shape"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "plan_validate"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "plan_validate",
                "action": {
                    "mode": "shape",
                    "steps": _STEPS,
                    "known_apps": ["file_search", "csv_table"],
                },
            }), "execute")
            assert executed["success"] is True
            assert executed["mode"] == "shape"
            assert executed["step_count"] == 2
            assert executed["valid"] is True
            assert executed["issue_count"] == 0
            assert isinstance(executed["workflow_params"], str) and executed["workflow_params"]
        finally:
            stop_services(services)


def test_empty_steps_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "plan_validate")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "plan_validate",
                "action": {"mode": "shape", "steps": ""},
            }), "execute")
            assert executed["success"] is False
            assert "steps" in executed["error"]
        finally:
            stop_services(services)
