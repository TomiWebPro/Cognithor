"""git: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, run a real read-only git command inside a local temp repo (seeded with
user.email/user.name just like tests/sim_observe.py), and confirm the
commit-confirmation gate fails cleanly. All through tests/app_check.py.
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def _init_repo(work: Path) -> None:
    """Deterministic offline repo so git needs no network/global identity."""
    def git(*args: str) -> None:
        proc = subprocess.run(
            ["git", "-C", str(work), *args],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, f"git {args} failed: {proc.stderr}"

    git("init", "-q")
    git("config", "user.email", "observer@example.invalid")
    git("config", "user.name", "Observer")
    (work / "tracked.txt").write_text("v1\n")
    git("add", "tracked.txt")
    git("commit", "-q", "-m", "initial")


def test_manifest_valid() -> None:
    assert check_manifest("git") == []


def test_open_execute_log() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = tmp / "work"
        work.mkdir()
        _init_repo(work)

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "git")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "git",
                "tab_label": "Repo",
                "params": {"working_dir": str(work)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "git"

            # Real execute through the dispatch simulator path. Assert on the
            # result's observable fields, not on wording from the interface.
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "git",
                "tab_label": "Repo",
                "action": {"operation": "log", "working_dir": str(work), "limit": 1},
            }), "execute")
            assert executed["success"] is True
            assert executed["operation"] == "log"
            assert executed["exit_code"] == 0
            assert "initial" in executed["stdout"]
        finally:
            stop_services(services)


def test_commit_without_confirm_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = tmp / "work"
        work.mkdir()
        _init_repo(work)

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "git")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "git",
                "action": {
                    "operation": "commit",
                    "working_dir": str(work),
                    "message": "should not happen",
                },
            }), "execute")
            assert executed["success"] is False
            assert executed["error"]
            assert executed["exit_code"] == -1
        finally:
            stop_services(services)
