"""workflow: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute the built-in search->read->edit->test recipe, and confirm the
result flows back through _dispatch exactly as a human would drive
`python main.py -s`.

The open interface only shows the pending request ("Not executed yet"); the
fanned-out stage list appears on the execute result. Tests observe structure,
not wording.
"""

from __future__ import annotations

import logging

import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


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
    assert check_manifest("workflow") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "workflow")

            # open a tab (protocol loop step). The open interface only shows the
            # pending request; the stage list appears only after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "workflow",
                "params": {"recipe": "search_read_edit_test", "query": "TODO"},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "workflow"

            # real execute through the simulator path: the built-in recipe fans
            # out one tab per stage via _open_tabs (uninstalled stages are
            # skipped by process_tab_operations, which must not abort the turn).
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "workflow",
                "action": {"recipe": "search_read_edit_test", "query": "TODO"},
            }), "execute")
            assert executed["success"] is True
            assert executed["recipe"] == "search_read_edit_test"
            assert executed["step_count"] == 4
            assert executed["opened_tabs"] == 4
            assert len(executed["steps"]) == 4
            assert isinstance(executed["plan"], str)
        finally:
            stop_services(services)


def test_custom_recipe_without_steps_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "workflow")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "workflow",
                "action": {"recipe": "custom"},
            }), "execute")
            assert executed["success"] is False
            assert "stepsJson" in executed["error"]
        finally:
            stop_services(services)
