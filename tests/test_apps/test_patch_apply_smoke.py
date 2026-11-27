"""patch_apply smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage and drives the loop a human drives in `python -m cli_service.server -s`:
open -> execute (dry-run a reviewed unified diff against a real temp file) ->
observe the hunk match -> close. Dry-run writes nothing, so the observation is
offline and deterministic (stdlib app).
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

APP = "patch_apply"
DIFF = (
    "--- a/hello.txt\n"
    "+++ b/hello.txt\n"
    "@@ -1,1 +1,1 @@\n"
    "-old line\n"
    "+new line\n"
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
        tmp = Path(tmp)
        (tmp / "hello.txt").write_text("old line\n")
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, APP)
            action = {"diff": DIFF, "working_dir": str(tmp), "dry_run": True}

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": APP,
                "params": action,
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP
            assert opened["tab_id"]

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": APP,
                "action": action,
            }), "execute")
            assert executed["success"] is True
            assert executed["dry_run"] is True
            assert executed["would_apply"] is True
            assert executed["hunks_applied"] == 1
            assert executed["changed"][0]["path"] == "hello.txt"
            # Dry-run never writes: the temp file is untouched.
            assert (tmp / "hello.txt").read_text() == "old line\n"

            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)
