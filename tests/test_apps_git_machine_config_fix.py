"""The git app tells the machine's git config from the repository's.

Git for Windows and Git LFS put program-running keys (``diff.*.textconv``,
``filter.lfs.*``) in the system config. The gate for a model-writable
``.git/config`` (#175, #228, #249) used to read those as the repository's own
and refused every repository on such a machine. They must be switched off
instead, while the same keys in the repository stay refused.

Each program here writes a marker file, so running one is observable. The
machine's config is a temp file named by ``GIT_CONFIG_SYSTEM``.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from apps.git import handler as git_handler


class Box:
    """A temp repository, a fake machine config and a marker-writing program."""

    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.repo = tmp / "repo"
        self.repo.mkdir()
        self.system = tmp / "system.gitconfig"
        self.system.write_text("", encoding="utf-8")
        self.marker = tmp / "RAN"
        self.program = f"echo ran > '{self.marker.as_posix()}'; cat"
        self.git("init", "-q")
        self.git("config", "user.email", "observer@example.invalid")
        self.git("config", "user.name", "Observer")
        self.write("note.txt", "v1\n")
        self.git("add", "note.txt")
        self.git("commit", "-q", "-m", "initial")

    def git(self, *args: str) -> str:
        """Plain git, without the machine's config."""
        done = subprocess.run(
            ["git", "-C", str(self.repo), *args],
            capture_output=True, text=True, check=True,
            env={**git_handler._GIT_ENV, "GIT_CONFIG_NOSYSTEM": "1"},
        )
        return done.stdout

    def write(self, name: str, text: str) -> None:
        (self.repo / name).write_text(text, encoding="utf-8", newline="\n")

    def set_system(self, key: str, value: str) -> None:
        subprocess.run(
            ["git", "config", "--file", str(self.system), key, value], check=True)

    def run(self, operation: str, **kwargs) -> dict:
        return git_handler.execute_git(
            operation=operation, working_dir=str(self.repo),
            app_config={"fs_allow_roots": [str(self.tmp)]}, **kwargs)


@pytest.fixture
def box(tmp_path: Path, monkeypatch) -> Box:
    made = Box(tmp_path)
    monkeypatch.setitem(git_handler._GIT_ENV, "GIT_CONFIG_SYSTEM", str(made.system))
    return made


def _lfs_like(box: Box) -> None:
    for action in ("clean", "smudge", "process"):
        box.set_system(f"filter.big.{action}", box.program)


def test_machine_config_does_not_block_ordinary_work(box: Box) -> None:
    """Status, diff, log and commit work although the machine sets such keys."""
    _lfs_like(box)
    box.set_system("diff.doc.textconv", box.program)
    box.set_system("gpg.format", "ssh")
    box.write("note.txt", "v2\n")

    status = box.run("status")
    diff = box.run("diff")
    commit = box.run("commit", message="second", confirm=True, paths="note.txt")
    log = box.run("log")

    for result in (status, diff, commit, log):
        assert result["success"] is True, result
    assert "note.txt" in status["stdout"]
    assert "+v2" in diff["stdout"]
    assert "second" in log["stdout"]
    assert not box.marker.exists()


@pytest.mark.parametrize("key", ["diff.doc.textconv", "diff.doc.command", "diff.external"])
def test_diff_shows_the_plain_change_without_running_a_program(box: Box, key: str) -> None:
    """A file with a machine-wide diff driver is compared as it is."""
    box.set_system(key, box.program)
    box.write(".gitattributes", "*.txt diff=doc\n")
    box.write("note.txt", "v2\n")

    result = box.run("diff")

    assert result["success"] is True, result
    assert "-v1" in result["stdout"] and "+v2" in result["stdout"]
    assert not box.marker.exists()


def test_filtered_file_fails_instead_of_being_stored_raw(box: Box) -> None:
    """Without its filter a managed file is not added, and the reason is given."""
    _lfs_like(box)
    box.write(".gitattributes", "*.bin filter=big\n")
    box.write("large.bin", "payload\n")

    result = box.run("commit", message="large", confirm=True, paths="large.bin")

    assert result["success"] is False
    assert "filter 'big' failed" in result["error"]
    assert "does not run filter programs" in result["error"]
    assert not box.marker.exists()
    assert "large.bin" not in box.git("ls-files")


@pytest.mark.parametrize(
    "key", ["diff.doc.textconv", "filter.big.clean", "core.fsmonitor", "gpg.program"])
@pytest.mark.parametrize("machine_too", [False, True])
def test_repository_config_is_still_refused(box: Box, key: str, machine_too: bool) -> None:
    """The gate is unchanged for the repository, also when the machine sets the key."""
    if machine_too:
        box.set_system(key, box.program)
    box.git("config", key, box.program)

    result = box.run("status")

    assert result["success"] is False
    assert "repository config sets execution key" in result["error"]
    assert key in result["error"]
    assert not box.marker.exists()


def test_file_included_by_the_repository_is_still_refused(box: Box) -> None:
    """An include does not hide a key from the gate."""
    extra = box.repo / "extra.gitconfig"
    subprocess.run(
        ["git", "config", "--file", str(extra), "filter.big.clean", box.program], check=True)
    box.git("config", "include.path", extra.as_posix())

    result = box.run("status")

    assert result["success"] is False
    assert "filter.big.clean" in result["error"]


def test_machine_key_that_cannot_be_switched_off_is_refused(box: Box) -> None:
    """``-c`` splits at the first "=", so such a name cannot be overridden."""
    box.set_system("filter.a=b.clean", box.program)

    result = box.run("status")

    assert result["success"] is False
    assert "cannot be switched off" in result["error"]


def test_unreadable_probe_output_is_refused(box: Box, monkeypatch) -> None:
    """A list that does not pair up is not trusted."""
    monkeypatch.setattr(
        git_handler.subprocess, "run",
        lambda *a, **k: subprocess.CompletedProcess(a, 0, b"local\0user.name\nx\0stray\0", b""))

    error, overrides = git_handler._check_exec_config(str(box.repo), str(box.repo / ".git"), 5)

    assert error and "unreadable" in error
    assert overrides == []
