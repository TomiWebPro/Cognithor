"""git: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, run real git operations against a temp repo, and confirm results flow back
through _dispatch. The repo is initialized offline with the same
user.email/user.name fixture used by tests/sim_observe.py.
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def _make_repo(work: Path) -> None:
    """Offline local git repo with identity set (no global config needed)."""

    def git(*args: str) -> None:
        subprocess.run(
            ["git", "-C", str(work)] + list(args),
            capture_output=True,
            text=True,
            check=True,
        )

    git("init", "-q")
    git("config", "user.email", "observer@example.invalid")
    git("config", "user.name", "Observer")
    (work / "tracked.txt").write_text("v1\n")
    git("add", "tracked.txt")
    git("commit", "-q", "-m", "initial")


def test_manifest_valid() -> None:
    assert check_manifest("git") == []


def test_open_execute_on_temp_repo() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = tmp / "work"
        work.mkdir()
        _make_repo(work)

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "git")

            # open returns the tab handle; git output appears only after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "git",
                "tab_label": "Repo",
                "params": {"working_dir": str(work)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "git"

            # real read-only execute through the simulator path
            status = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "git",
                "tab_label": "Repo",
                "action": {"operation": "status", "working_dir": str(work)},
            }), "execute")
            assert status["success"] is True
            assert status["exit_code"] == 0
            assert status["operation"] == "status"
            assert status["working_dir"] == str(work)
            assert isinstance(status["stdout"], str)

            # real state-changing execute (confirm gate) with the repo fixture
            (work / "tracked.txt").write_text("v2\n")
            committed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "git",
                "tab_label": "Repo",
                "action": {
                    "operation": "commit",
                    "working_dir": str(work),
                    "message": "smoke commit",
                    "confirm": True,
                },
            }), "execute")
            assert committed["success"] is True
            assert committed["exit_code"] == 0
            assert committed["operation"] == "commit"

            # protocol loop "see": the rebuilt context surfaces the git tab
            ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                       if r.get("type") == "context")
            assert "git" in ctx
        finally:
            stop_services(services)


def test_commit_without_confirm_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = tmp / "work"
        work.mkdir()
        _make_repo(work)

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
