"""read_from_file smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage and drives the loop a human drives in `python -m cli_service.server -s`:
open -> execute -> observe the capped content -> close.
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
    assert check_manifest("read_from_file") == []


def test_open_execute_observe_close() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        target = tmp / "note.txt"
        content = "line one\nline two\n"
        target.write_text(content, encoding="utf-8")

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "read_from_file")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "read_from_file",
                "params": {"filePath": str(target)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "read_from_file"

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "read_from_file",
                "action": {"filePath": str(target)},
            }), "execute")
            assert executed["success"] is True
            assert "line one" in executed["content"]
            assert executed["path"] == str(target)
            assert executed["line_count"] == 2
            assert executed["char_count"] == len(content)
            assert executed["truncated"] is False

            # close is part of the protocol loop; observe the acknowledgement.
            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)
