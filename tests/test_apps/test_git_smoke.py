"""git smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage and drives the loop a human drives in `python -m cli_service.server -s`:
open -> execute (read-only git status against a real temp repo) -> observe the
capped git output -> close. The repo is an offline temp fixture with an explicit
identity, so the observation is deterministic and needs no global git config.
"""

from __future__ import annotations

import logging
import subprocess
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

APP = "git"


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
    # Leave an unstaged edit so `git status` has a visible, stable row to observe.
    (repo / "tracked.txt").write_text("v2\n")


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
        work = tmp / "work"
        work.mkdir()
        _init_repo(work)

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, APP)

            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": APP,
                "params": {"working_dir": str(work)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP
            assert opened["tab_id"]

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": APP,
                "action": {"operation": "status", "working_dir": str(work)},
            }), "execute")
            assert executed["success"] is True
            assert executed["operation"] == "status"
            assert executed["exit_code"] == 0
            assert isinstance(executed["stdout"], str)
            assert "tracked.txt" in executed["stdout"]

            closed = result_of(dispatch(services, agent_id, {
                "command": "close",
                "tab_id": opened["tab_id"],
            }), "close")
            assert closed["status"] == "closed"
        finally:
            stop_services(services)
