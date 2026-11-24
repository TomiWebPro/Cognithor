"""git: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab on a temp repo (user.email/name set, like tests/sim_observe.py), execute a
real status, and read the structured result through _dispatch exactly as a
human drives the simulator.
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def _make_repo(repo: Path) -> None:
    def git(*args: str) -> None:
        subprocess.run(
            ["git", "-C", str(repo)] + list(args),
            capture_output=True, text=True, check=True,
        )

    repo.mkdir(parents=True, exist_ok=True)
    git("init", "-q")
    git("config", "user.email", "observer@example.invalid")
    git("config", "user.name", "Observer")
    (repo / "tracked.txt").write_text("v1\n")
    git("add", "tracked.txt")
    git("commit", "-q", "-m", "initial")


def test_manifest_valid() -> None:
    assert check_manifest("git") == []


def test_open_status_and_confirm_guard() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        repo = tmp / "repo"
        _make_repo(repo)

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "git")

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "git",
                "params": {"working_dir": str(repo)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "git"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "git",
                "action": {"operation": "status", "working_dir": str(repo)},
            }), "execute")
            assert executed["success"] is True
            assert executed["exit_code"] == 0
            assert executed["operation"] == "status"
            assert isinstance(executed["stdout"], str)

            # clean error path: a commit is a state change and needs confirm=true
            denied = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "git",
                "action": {
                    "operation": "commit",
                    "working_dir": str(repo),
                    "message": "should not happen",
                },
            }), "execute")
            assert denied["success"] is False
            assert "confirm" in denied["error"]
        finally:
            stop_services(services)
