"""git: manifest check + one real status through the simulator path.

One smoke per app (agent.md Testing rules): manifest validity, install, open a
tab, execute a read-only git operation against a real temp repo (created with
user.email/user.name set, as in tests/sim_observe.py), and confirm the result
flows back through _dispatch. Open only reports status + app_id; the execute
result is where real output is checked.
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def _init_repo(repo: Path) -> None:
    """Offline temp repo with an identity, so git never needs global config."""
    def git(*args: str) -> None:
        proc = subprocess.run(
            ["git", "-C", str(repo)] + list(args),
            capture_output=True, text=True,
        )
        assert proc.returncode == 0, f"git {args} failed: {proc.stderr}"

    git("init", "-q")
    git("config", "user.email", "observer@example.invalid")
    git("config", "user.name", "Observer")
    (repo / "tracked.txt").write_text("v1\n")
    git("add", "tracked.txt")
    git("commit", "-q", "-m", "initial")


def test_manifest_valid() -> None:
    assert check_manifest("git") == []


def test_open_execute_status() -> None:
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
                "params": {"working_dir": str(work)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "git"

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "git",
                "action": {"operation": "status", "working_dir": str(work)},
            }), "execute")
            assert executed["success"] is True
            assert executed["operation"] == "status"
            assert executed["exit_code"] == 0
            assert isinstance(executed["stdout"], str)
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
            assert executed.get("error")
        finally:
            stop_services(services)
