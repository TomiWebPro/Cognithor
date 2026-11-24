"""stage_digest: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real digest over two inline tabs, and confirm the result flows
back through _dispatch exactly as a human would drive `python main.py -s`.

The open interface only shows the pending request; the per-tab digest appears
on the execute result. Tests observe structure, not wording.
"""

from __future__ import annotations

import logging

import tempfile
from pathlib import Path

import pytest

from app_check import (
    check_manifest,
    dispatch,
    install_app,
    load_handler_class,
    make_services,
    result_of,
    stop_services,
)

_TABS = [
    {
        "app_id": "file_search",
        "tab_label": "s1",
        "result": {"success": True, "match_count": 2},
    },
    {
        "app_id": "read_from_file",
        "tab_label": "r1",
        "result": {"success": True, "path": "notes.md"},
    },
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
    assert check_manifest("stage_digest") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "stage_digest")

            # open a tab (protocol loop step). The open interface only shows the
            # pending request; the digest appears only after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "stage_digest",
                "params": {"recipe": "search_read_edit_test", "tabs": _TABS},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "stage_digest"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "stage_digest",
                "action": {"recipe": "search_read_edit_test", "tabs": _TABS},
            }), "execute")
            assert executed["success"] is True
            assert executed["source"] == "tabs"
            assert executed["tab_count"] == 2
            assert isinstance(executed["tabs"], list) and len(executed["tabs"]) == 2
            assert isinstance(executed["present"], list)
            assert isinstance(executed["missing"], list)
            assert isinstance(executed["digest"], str) and executed["digest"]
            assert isinstance(executed["handoff_json"], str) and executed["handoff_json"]
        finally:
            stop_services(services)


def test_no_tab_source_fails_cleanly() -> None:
    # The runner injects a trusted agent_id into every dispatched action, so the
    # "no tab source" branch is not reachable through _dispatch. Drive the
    # handler directly to observe that clean failure path.
    handler = load_handler_class("stage_digest")()
    result = handler.execute({})
    assert result["success"] is False
    assert "tab source" in result["error"]
