"""terminal / git read child output through a bounded reader (#305).

`terminal.execute_command` no longer `communicate()`s the child to EOF: two
reader threads each take at most `max_output_chars + 1` chars per stream, and
when the bound is hit the whole process group is killed so no further bytes
are produced or held. `git._run_git` has the same shape with a byte bound.
`_cap_output` still renders the capped text; `*_chars` report the bounded
volume actually observed, and `*_truncated` flags the early kill.

Observation smokes: drive the real handlers with recording `Popen` stand-ins
returning an oversized result, and READ what reaches the result (bounded
chars, capped rendered text, truncated flag). Structural checks pin the
bounded reader. No app/core edits beyond the two handlers.
"""

from __future__ import annotations

import inspect
import subprocess
import sys
from types import SimpleNamespace

from apps.git import handler as git_handler
from apps.terminal import handler as terminal_handler

BIG_OUTPUT = "x" * 50_001


class _BoundedFakeStream:
    """Mimics a pipe: read(n) returns at most n chars, then EOF."""

    def __init__(self, data: str) -> None:
        self._data = data

    def read(self, n: int = -1):
        chunk, self._data = self._data[:n], self._data[n:]
        return chunk

    def close(self) -> None:
        pass


class _FakePopen:
    pid = 616161
    returncode = 0

    def __init__(self, seen: dict) -> None:
        self._seen = seen
        self.stdout = _BoundedFakeStream(BIG_OUTPUT)
        self.stderr = _BoundedFakeStream(BIG_OUTPUT)
        self.killed = False

    def wait(self, timeout=None):
        self._seen["wait_timeout"] = timeout
        return 0

    def kill(self) -> None:
        self.killed = True


def _fake_popen(seen: dict):
    def popen(argv, **kwargs):
        seen["argv"] = argv
        seen["kwargs"] = kwargs
        fake = _FakePopen(seen)
        seen["proc"] = fake
        return fake
    return popen


def test_terminal_result_is_bounded_before_capping_fix(monkeypatch) -> None:
    """#305 fixed: the parent never holds the full stream; counts are bounded."""
    seen: dict = {}
    monkeypatch.setattr(terminal_handler.subprocess, "Popen", _fake_popen(seen))
    monkeypatch.setattr(terminal_handler.os, "getpgid", lambda pid: 999999)
    monkeypatch.setattr(terminal_handler, "_kill_process_group", lambda pgid, proc: None)

    result = terminal_handler.execute_command("echo fix-305")

    assert seen["kwargs"]["stdout"] is subprocess.PIPE
    assert seen["kwargs"]["stderr"] is subprocess.PIPE
    # Bounded: observed volume is max_output_chars + 1, not the 50k stream.
    assert result["stdout_chars"] == terminal_handler._DEFAULT_MAX_OUTPUT_CHARS + 1
    assert result["stderr_chars"] == terminal_handler._DEFAULT_MAX_OUTPUT_CHARS + 1
    assert len(result["stdout"]) < len(BIG_OUTPUT)
    assert "[truncated]" in result["stdout"]
    assert result["stdout_truncated"] is True
    assert result["success"] is True


class _BoundedFakeByteStream:
    """Mimics a binary pipe for the git runner: read(n) takes at most n bytes."""

    def __init__(self, data: bytes) -> None:
        self._data = data

    def read(self, n: int = -1):
        chunk, self._data = self._data[:n], self._data[n:]
        return chunk

    def close(self) -> None:
        pass


class _FakeGitPopen(_FakePopen):
    def __init__(self, seen: dict) -> None:
        super().__init__(seen)
        payload = BIG_OUTPUT.encode()
        self.stdout = _BoundedFakeByteStream(payload)
        self.stderr = _BoundedFakeByteStream(payload)


def _fake_git_popen(seen: dict):
    def popen(argv, **kwargs):
        seen["argv"] = argv
        seen["kwargs"] = kwargs
        fake = _FakeGitPopen(seen)
        seen["proc"] = fake
        return fake
    return popen


def test_git_runner_is_byte_bounded_fix(monkeypatch, tmp_path) -> None:
    """#305 fixed: git's runner reads at most _RESULT_MAX_CHARS + 1 bytes."""
    seen: dict = {}
    monkeypatch.setattr(git_handler.subprocess, "Popen", _fake_git_popen(seen))

    completed = git_handler._run_git(
        repo=str(tmp_path),
        gitdir=str(tmp_path / ".git"),
        args=["diff"],
        timeout_seconds=5,
    )

    assert seen["kwargs"]["stdout"] is subprocess.PIPE
    assert "capture_output" not in seen["kwargs"]
    assert len(completed.stdout) == git_handler._RESULT_MAX_CHARS + 1
    assert len(completed.stdout) < len(BIG_OUTPUT)


def test_bounded_reader_pattern_is_present_fix() -> None:
    """#305 fixed: both call sites bound reads and kill the producer."""
    assert "_communicate_bounded" in inspect.getsource(terminal_handler)
    helper_src = inspect.getsource(terminal_handler._communicate_bounded)
    assert ".read(limit)" in helper_src
    assert "_kill_process_group" in helper_src

    git_src = inspect.getsource(git_handler._run_git)
    assert "capture_output" not in git_src
    assert ".read(limit)" in git_src
