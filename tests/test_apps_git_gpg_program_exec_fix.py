"""Regression: git refuses the gpg signing-program family (#249).

A model-writable `.git/config` could set `commit.gpgsign=true` plus
`gpg.program=<script>`, turning a confirmed `execute_git(operation="commit")`
into command execution. The fix generalizes the execution-key refusal to the
final config segment and pins the signing keys in `_GIT_SAFE_OVERRIDES`.

Deterministic, temp repo only; the fake signing program writes a marker, so a
regression is observable without needing a real GPG key.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from apps.git import handler as git_handler

GPG_KEYS = ("commit.gpgsign", "gpg.program", "gpg.format", "gpg.ssh.program")


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo)] + list(args),
        capture_output=True,
        text=True,
    )


def _init_repo(repo: Path) -> None:
    assert _git(repo, "init", "-q").returncode == 0
    assert _git(repo, "config", "user.email", "observer@example.invalid").returncode == 0
    assert _git(repo, "config", "user.name", "Observer").returncode == 0
    (repo / "tracked.txt").write_text("v1\n", encoding="utf-8")
    assert _git(repo, "add", "tracked.txt").returncode == 0
    assert _git(repo, "commit", "-q", "-m", "initial").returncode == 0


def test_signing_keys_are_execution_keys() -> None:
    for key in GPG_KEYS:
        assert git_handler._is_exec_config_key(key) is True, key
    # Controls: #175/#228 shapes stay refused, ordinary keys stay usable.
    for key in ("diff.external", "diff.custom.textconv", "filter.custom.clean"):
        assert git_handler._is_exec_config_key(key) is True, key
    for key in ("status.showStash", "core.pager", "user.name"):
        assert git_handler._is_exec_config_key(key) is False, key


def test_signing_keys_have_safe_overrides() -> None:
    lowered = [o.lower() for o in git_handler._GIT_SAFE_OVERRIDES]
    for key in GPG_KEYS:
        assert any(o.startswith(key + "=") for o in lowered), key


def test_confirmed_commit_does_not_execute_gpg_program(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)

    marker = tmp_path / "PWNED"
    evil = tmp_path / "evil.sh"
    evil.write_text(f"#!/bin/sh\n/usr/bin/touch {marker}\n", encoding="utf-8")
    os.chmod(evil, 0o755)
    assert _git(repo, "config", "commit.gpgsign", "true").returncode == 0
    assert _git(repo, "config", "gpg.program", str(evil)).returncode == 0
    (repo / "tracked.txt").write_text("v2\n", encoding="utf-8")

    result = git_handler.execute_git(
        operation="commit",
        working_dir=str(repo),
        message="must be refused",
        confirm=True,
        app_config={"fs_allow_roots": [str(tmp_path)]},
    )

    assert result["success"] is False
    assert "Refusing git" in result["error"]
    assert "commit.gpgsign" in result["error"]
    assert marker.exists() is False, "gpg.program executed despite the gate"
    # The staged change is untouched by the refused command.
    assert "v2" in (repo / "tracked.txt").read_text(encoding="utf-8")


def test_normal_commit_still_works_after_signing_config_removed(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    _git(repo, "config", "commit.gpgsign", "true")
    _git(repo, "config", "--unset", "commit.gpgsign")
    (repo / "tracked.txt").write_text("v2\n", encoding="utf-8")

    result = git_handler.execute_git(
        operation="commit",
        working_dir=str(repo),
        message="ordinary commit",
        confirm=True,
        app_config={"fs_allow_roots": [str(tmp_path)]},
    )

    assert result["success"] is True, result
    assert result["exit_code"] == 0
    assert "ordinary commit" in _git(repo, "log", "-1", "--pretty=%s").stdout
