"""git: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): build an offline temp repo, open a
tab scoped to it, execute a real read-only git operation, and confirm the
result flows back through _dispatch. The open interface only shows the pending
request; the git result is asserted on the execute result.
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def _make_repo(work: Path) -> None:
    def git(*args: str) -> None:
        subprocess.run(
            ["git", "-C", str(work), *args],
            capture_output=True, text=True, check=True,
        )

    git("init", "-q")
    git("config", "user.email", "tester@example.invalid")
    git("config", "user.name", "Test User")
    (work / "tracked.txt").write_text("v1\n")
    git("add", "tracked.txt")
    git("commit", "-q", "-m", "initial")


def test_manifest_valid() -> None:
    assert check_manifest("git") == []


def test_open_execute_status_in_temp_repo() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = tmp / "repo"
        work.mkdir()
        _make_repo(work)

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

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "git",
                "tab_label": "Repo",
                "action": {"operation": "status", "working_dir": str(work)},
            }), "execute")
            assert executed["success"] is True
            assert executed["operation"] == "status"
            assert executed["exit_code"] == 0
        finally:
            stop_services(services)


def test_commit_without_confirm_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = tmp / "repo"
        work.mkdir()
        _make_repo(work)
        (work / "tracked.txt").write_text("v2\n")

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
            assert "confirm" in executed["error"]
        finally:
            stop_services(services)
