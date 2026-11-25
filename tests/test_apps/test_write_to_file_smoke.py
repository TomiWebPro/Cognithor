"""write_to_file smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage and verifies the write->read roundtrip a human would observe in
`python -m cli_service.server -s`: open -> execute -> read back -> close.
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
    assert check_manifest("write_to_file") == []


def test_open_execute_readback_close() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        target = tmp / "out" / "note.txt"
        content = "gap smoke roundtrip\nsecond line\n"

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "write_to_file")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "write_to_file",
                "params": {"filePath": str(target)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "write_to_file"

            written = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "write_to_file",
                "action": {"filePath": str(target), "content": content},
            }), "execute")
            assert written["success"] is True
            assert target.read_text(encoding="utf-8") == content

            # observe the written file through read_from_file in the same loop
            install_app(services, agent_id, "read_from_file")
            read_back = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "read_from_file",
                "action": {"filePath": str(target)},
            }), "execute")
            assert read_back["success"] is True
            assert "gap smoke roundtrip" in read_back["content"]

            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)
