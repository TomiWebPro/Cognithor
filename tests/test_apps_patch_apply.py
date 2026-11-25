"""patch_apply: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, dry-run a reviewed unified diff against a real path-guarded temp file, and
confirm results flow back through _dispatch exactly as a human would drive
`python -m cli_service.server -s`. The open interface only shows the pending
request; the hunk match appears after execute. No real write is performed.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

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
    assert check_manifest("patch_apply") == []


def test_open_execute_and_dry_run() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "hello.txt").write_text("old line\n")
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "patch_apply")
            action = {"diff": DIFF, "working_dir": str(tmp), "dry_run": True}

            # Open the tab (protocol loop step). Assert only the open contract;
            # the dry-run result is not on the pre-execute interface.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "patch_apply",
                "params": action,
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "patch_apply"

            # Real execute through the simulator path (dry-run: no writes).
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "patch_apply",
                "action": action,
            }), "execute")
            assert executed["success"] is True
            assert executed["dry_run"] is True
            assert executed["would_apply"] is True
            assert executed["hunks_applied"] == 1
            assert executed["changed"][0]["path"] == "hello.txt"
            # Dry-run never writes: the temp file is untouched.
            assert (tmp / "hello.txt").read_text() == "old line\n"
        finally:
            stop_services(services)


def test_no_diff_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "patch_apply")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "patch_apply",
                "action": {"diff": ""},
            }), "execute")
            assert executed["success"] is False
            assert "diff is required" in executed["error"]
        finally:
            stop_services(services)
