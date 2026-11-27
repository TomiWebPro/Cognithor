"""file_watch smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage and drives the loop a human drives in `python -m cli_service.server -s`:
open -> execute -> observe the detected change -> close.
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
    assert check_manifest("file_watch") == []


def test_open_execute_observe_close() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        watched = tmp / "watched"
        watched.mkdir()
        (watched / "a.txt").write_text("one")

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "file_watch")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "file_watch",
                "params": {"path": str(watched)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "file_watch"

            # baseline snapshot through the simulator path
            first = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "file_watch",
                "action": {"path": str(watched)},
            }), "execute")
            assert first["success"] is True
            assert "a.txt" in first["snapshot"]
            assert first["has_changes"] is False
            assert first["compared"] is False

            # change the tree, then observe the diff against the prior snapshot
            (watched / "b.txt").write_text("two")
            second = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "file_watch",
                "action": {"path": str(watched), "previous_snapshot": first["snapshot"]},
            }), "execute")
            assert second["success"] is True
            assert second["has_changes"] is True
            assert second["compared"] is True
            assert "b.txt" in second["changes"]["added"]

            # close is part of the protocol loop; observe the acknowledgement.
            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)
