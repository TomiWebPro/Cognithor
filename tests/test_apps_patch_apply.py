"""patch_apply: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, dry-run a tiny unified diff against a path-guarded temp file, and confirm
the hunk report flows back through _dispatch exactly as a human would drive
`python main.py -s`.

The open interface only shows the pending request ("Not executed yet"); the
apply report appears on the execute result. Tests observe structure, not
wording.
"""

from __future__ import annotations

import logging

from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_DIFF = (
    "--- a/note.txt\n+++ b/note.txt\n"
    "@@ -1,3 +1,3 @@\n"
    " alpha\n-beta\n+BETA\n"
    " gamma\n"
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


def test_open_execute_and_observe(tmp_path: Path) -> None:
    (tmp_path / "note.txt").write_text("alpha\nbeta\ngamma\n")
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "patch_apply")

        # open a tab (protocol loop step). The open interface only shows the
        # pending request; the apply report appears only after execute.
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "patch_apply",
            "params": {"diff": _DIFF[:40]},
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "patch_apply"

        # real execute through the simulator path (dry-run: no writes)
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "patch_apply",
            "action": {"diff": _DIFF, "dry_run": True, "working_dir": str(tmp_path)},
        }), "execute")
        assert executed["success"] is True
        assert executed["dry_run"] is True
        assert executed["would_apply"] is True
        assert executed["changed"][0]["path"] == "note.txt"
        assert executed["hunks_applied"] == 1
        assert executed["hunks_failed"] == 0
        assert executed["written"] is False
        assert isinstance(executed["verify_hint"], str) and executed["verify_hint"]
    finally:
        stop_services(services)


def test_invalid_diff_fails_cleanly(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "patch_apply")
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "patch_apply",
            "action": {"diff": "garbage not a diff", "dry_run": True},
        }), "execute")
        assert executed["success"] is False
        assert "diff" in executed["error"]
    finally:
        stop_services(services)
