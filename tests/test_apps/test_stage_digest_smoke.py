"""stage_digest smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage for the stage_digest app and drives the loop a human drives in
`python -m cli_service.server -s`: open -> execute (digest two inline tabs) ->
observe the staged handoff -> close. The tabs are inline, so the observation
is offline and deterministic.
"""

from __future__ import annotations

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

APP = "stage_digest"
TABS = [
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
ACTION = {"recipe": "search_read_edit_test", "tabs": TABS}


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
                "params": {"recipe": "search_read_edit_test", "tabs": TABS},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP

            digested = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": APP,
                "action": ACTION,
            }), "execute")
            assert digested["success"] is True
            assert digested["source"] == "tabs"
            assert digested["tab_count"] == 2
            assert isinstance(digested["tabs"], list) and len(digested["tabs"]) == 2
            assert isinstance(digested["present"], list)
            assert isinstance(digested["missing"], list)
            assert isinstance(digested["digest"], str) and digested["digest"]
            assert isinstance(digested["handoff_json"], str) and digested["handoff_json"]

            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)
