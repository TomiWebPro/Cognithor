"""git: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, run a real git operation against a temporary repo, and confirm output
flows back through _dispatch exactly as a human would drive `python main.py -s`.

The temp repo fixture mirrors tests/sim_observe.py (git init + user.email/name
set locally so the commit is offline and deterministic). Per the KNOWN BASELINE
(test_apps_file_search.py), open is asserted as status opened + app_id only;
real output is asserted on the execute result.
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo)] + list(args),
        capture_output=True,
        text=True,
    )


def test_manifest_valid() -> None:
    assert check_manifest("git") == []


def test_open_execute_and_reads_repo() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        repo = tmp / "repo"
        repo.mkdir()
        _git(repo, "init", "-q")
        _git(repo, "config", "user.email", "observer@example.invalid")
        _git(repo, "config", "user.name", "Observer")
        (repo / "tracked.txt").write_text("v1\n")
        _git(repo, "add", "tracked.txt")
        _git(repo, "commit", "-q", "-m", "baseline marker for git smoke")

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "git")

            # open a tab (protocol loop step) — open result is pre-execution
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "git",
                "params": {"working_dir": str(repo)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "git"

            # real git read through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "git",
                "action": {"operation": "log", "working_dir": str(repo), "limit": 5},
            }), "execute")
            assert executed["success"] is True
            assert executed["exit_code"] == 0
            assert executed["operation"] == "log"
            assert "baseline marker for git smoke" in executed["stdout"]
            assert executed["working_dir"] == str(repo)
        finally:
            stop_services(services)


def test_unconfirmed_commit_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        repo = tmp / "repo"
        repo.mkdir()
        _git(repo, "init", "-q")
        _git(repo, "config", "user.email", "observer@example.invalid")
        _git(repo, "config", "user.name", "Observer")

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "git")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "git",
                "action": {
                    "operation": "commit",
                    "working_dir": str(repo),
                    "paths": "tracked.txt",
                    "message": "should not happen",
                },
            }), "execute")
            assert executed["success"] is False
            assert executed["error"]
        finally:
            stop_services(services)
