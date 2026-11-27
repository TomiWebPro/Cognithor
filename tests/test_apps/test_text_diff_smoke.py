"""text_diff smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage for the text_diff app and drives the loop a human drives in
`python -m cli_service.server -s`: open -> execute -> observe the unified diff
-> close. Both sides are supplied inline, so the observation is offline and
deterministic (no path-guard filesystem reads involved).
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
    assert check_manifest("text_diff") == []


def test_open_execute_observe_close() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "text_diff")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "text_diff",
                "tab_label": "Zebra diff",
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "text_diff"

            before = "alpha\nbeta\ngamma\n"
            after = "alpha\nBETA\ngamma\n"
            diffed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "text_diff",
                "tab_label": "Zebra diff",
                "action": {"a": before, "b": after, "a_label": "before", "b_label": "after"},
            }), "execute")
            assert diffed["success"] is True
            assert diffed["changed"] is True
            assert diffed["lines_added"] == 1
            assert diffed["lines_removed"] == 1
            assert diffed["hunk_count"] == 1
            assert "-beta" in diffed["diff"]
            assert "+BETA" in diffed["diff"]
            assert diffed["truncated"] is False

            # Observe the unchanged case through the same tab (no changes).
            same = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "text_diff",
                "tab_label": "Zebra diff",
                "action": {"a": before, "b": before},
            }), "execute")
            assert same["success"] is True
            assert same["changed"] is False
            assert same["diff"] == ""

            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)
