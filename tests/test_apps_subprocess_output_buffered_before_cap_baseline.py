"""terminal / git fully buffer child output before applying the render cap (#305).

`terminal.execute_command` reads the child to EOF (`subprocess.Popen` +
`communicate()`) and only then runs `_cap_output` — the 4000-char cap bounds the
*rendered tab*, not the bytes held in the service process. `git._run_git` has
the same shape: `capture_output=True` materialises the whole stream and
`truncate_lines` runs later in the caller. Since `cat` and `ls` are allowlisted
inside a workspace-wide jail, an agent can force multi-megabyte buffers before
any truncation happens.

Observation smokes: drive the real handlers with recording `Popen` / `run`
stand-ins returning an oversized result, and READ what reaches the result (full
`*_chars` counters, capped rendered text). Structural checks pin the absent
bounded reader. KNOWN BASELINE for the still-open #305: the process-group
hardening changed the spawn API, not the buffering behaviour. No app/core edits
beyond the handler's existing spawn call.
"""

from __future__ import annotations

import inspect
import subprocess
import sys
from types import SimpleNamespace

import pytest

from apps.git import handler as git_handler
from apps.terminal import handler as terminal_handler

BIG_OUTPUT = "x" * 50_001


def _fake_run(seen: dict):
    def run(argv, **kwargs):
        seen["argv"] = argv
        seen["kwargs"] = kwargs
        return SimpleNamespace(
            stdout=BIG_OUTPUT,
            stderr=BIG_OUTPUT,
            returncode=0,
        )
    return run


class _FakePopen:
    pid = 616161
    returncode = 0

    def __init__(self, seen: dict) -> None:
        self._seen = seen

    def communicate(self, timeout=None):
        self._seen["communicate_timeout"] = timeout
        return BIG_OUTPUT, BIG_OUTPUT

    def kill(self) -> None:
        pass


def _fake_popen(seen: dict):
    def popen(argv, **kwargs):
        seen["argv"] = argv
        seen["kwargs"] = kwargs
        return _FakePopen(seen)
    return popen


def test_control_full_child_output_is_materialised_before_capping() -> None:
    """Control (#305): capture_output reads the child to EOF into parent
    memory; _cap_output only shortens the string afterwards.
    """
    result = subprocess.run(
        [sys.executable, "-c", "print('x' * 50000)"],
        capture_output=True,
        text=True,
    )
    assert len(result.stdout) >= 50_000  # no OS-level byte bound

    capped, total, truncated = terminal_handler._cap_output(result.stdout, 4000)
    assert total == len(result.stdout)
    assert truncated is True
    assert len(capped) < len(result.stdout)
    assert "[truncated]" in capped


def test_terminal_result_counts_full_output_but_renders_only_a_cap_known_baseline(
    monkeypatch,
) -> None:
    """KNOWN BASELINE (#305): terminal reports the uncapped char count while
    the tab carries a capped copy — proof the buffer came first.
    """
    seen: dict = {}
    monkeypatch.setattr(terminal_handler.subprocess, "Popen", _fake_popen(seen))

    result = terminal_handler.execute_command("echo baseline-305")

    # The child is read to EOF through pipes; no bounded reader is in play.
    assert seen["kwargs"]["stdout"] is subprocess.PIPE
    assert seen["kwargs"]["stderr"] is subprocess.PIPE
    assert "communicate_timeout" in seen
    assert result["stdout_chars"] == len(BIG_OUTPUT)
    assert result["stderr_chars"] == len(BIG_OUTPUT)
    assert len(result["stdout"]) < len(BIG_OUTPUT)
    assert "[truncated]" in result["stdout"]
    assert result["stdout_truncated"] is True


def test_git_runner_captures_the_full_stream_without_a_byte_bound_known_baseline(
    monkeypatch, tmp_path
) -> None:
    """KNOWN BASELINE (#305): git's runner also captures everything before
    the caller's line / char truncation can see it.
    """
    seen: dict = {}
    monkeypatch.setattr(subprocess, "run", _fake_run(seen))

    completed = git_handler._run_git(
        repo=str(tmp_path),
        gitdir=str(tmp_path / ".git"),
        args=["diff"],
        timeout_seconds=5,
    )

    assert seen["kwargs"]["capture_output"] is True
    assert "stdout=PIPE" not in seen["kwargs"]
    assert completed.stdout == BIG_OUTPUT  # whole stream in parent RAM


def test_bounded_reader_pattern_is_absent_known_baseline() -> None:
    """KNOWN BASELINE (#305): neither call site has the bounded-read +
    terminate/close pattern a memory-safe fix would introduce.
    """
    term_src = inspect.getsource(terminal_handler.execute_command)
    assert "subprocess.Popen(" in term_src
    assert "stdout=subprocess.PIPE" in term_src
    assert term_src.index("communicate(") < term_src.index("_cap_output(")
    assert ".read(" not in term_src
    assert "terminate()" not in term_src

    git_src = inspect.getsource(git_handler._run_git)
    assert "capture_output=True" in git_src
    assert ".read(" not in git_src
    assert "terminate()" not in git_src
