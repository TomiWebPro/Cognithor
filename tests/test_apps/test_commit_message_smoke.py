"""commit_message smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage for the commit_message app and drives the loop a human drives in
`python -m cli_service.server -s`: open -> execute (draft from a small inline
unified diff) -> observe the message -> close. The diff is inline, so the
observation is offline and deterministic.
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

APP = "commit_message"
DIFF = (
    "diff --git a/lib.py b/lib.py\n"
    "--- a/lib.py\n"
    "+++ b/lib.py\n"
    "@@ -1,2 +1,3 @@\n"
    " def f():\n"
    "-    return 1\n"
    "+    return 2\n"
    "+    # note\n"
)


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
                "params": {},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP

            drafted = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": APP,
                "action": {"text": DIFF},
            }), "execute")
            assert drafted["success"] is True
            assert drafted["ready"] is True
            assert drafted["message"].startswith("fix:")
            assert len(drafted["files_changed"]) == 1

            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)
