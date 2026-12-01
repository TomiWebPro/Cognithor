"""A terminal timeout (or a backgrounded child) must not orphan descendants (#467).

``subprocess.run(timeout=...)`` killed only the direct ``/bin/sh``; a
backgrounded ``sleep`` survived past the reported deadline in the same process
group. The handler now spawns with ``start_new_session=True``, captures the
group id, and ``os.killpg``s the whole tree on timeout — and again after a
successful call so a command that backgrounds a watcher cannot outlive its
result.

Observation smokes: a real shell call that backgrounds a sentinel child (READ
the process table via its recorded pgid), plus a recording Popen stand-in that
pins the group-kill call on the timeout branch. No wording snapshots.
"""

from __future__ import annotations

import inspect
import os
import subprocess
import time

import pytest

from apps.terminal import handler as terminal_handler

ISSUE_CONFIG = {"mode": "safe", "allow_shell": True, "max_timeout_ms": 200}
BACKGROUND = "sleep 5 & echo started"


def test_timeout_path_creates_and_kills_a_process_group() -> None:
    """#467 fixed: the spawn is a new session and timeout kills the group."""
    src = inspect.getsource(terminal_handler.execute_command)
    assert "subprocess.Popen(" in src
    assert "start_new_session=True" in src
    assert "subprocess.run(" not in src
    # The group kill lives in the bounded-reader helper, which runs on both
    # the timeout and the clean-exit branches (#467); execute_command only
    # interprets its (stdout, stderr, timed_out, hit_cap) verdict.
    assert "_communicate_bounded(" in src
    assert "proc.communicate(" not in src
    helper = inspect.getsource(terminal_handler._communicate_bounded)
    assert "_kill_process_group(pgid, proc)" in helper

    killer = inspect.getsource(terminal_handler._kill_process_group)
    assert "os.killpg(pgid, signal.SIGKILL)" in killer


def test_background_command_descendant_is_killed_at_the_deadline(tmp_path) -> None:
    """The issue's `sleep &` scenario leaves no process in the group.

    The shell itself exits at once, so the bounded reader returns promptly
    with success — the guarantee is that the backgrounded descendant is
    reaped as a tree (no stall, no orphan), not a timeout error.
    """
    pidfile = tmp_path / "pgid.txt"
    command = f"echo $$ > {pidfile}; sleep 30 &"
    started = time.monotonic()

    result = terminal_handler.execute_command(
        command,
        timeout_ms=200,
        app_config={
            "mode": "safe",
            "allow_shell": True,
            "max_timeout_ms": 200,
            "working_dir": str(tmp_path),
        },
    )
    elapsed = time.monotonic() - started

    assert result["success"] is True, result
    assert result.get("timed_out", False) is False
    assert elapsed < 5  # prompt return, not the 30s sleep

    pgid = int(pidfile.read_text().strip())
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        pytest.fail(f"process group {pgid} still has live children after the timeout")


def test_successful_call_does_not_leave_a_background_child() -> None:
    """A command that exits cleanly still has its background group reaped."""
    pidfile = "/tmp/cognithor_terminal_orphan_467.pid"
    if os.path.exists(pidfile):
        os.unlink(pidfile)
    command = f"echo $$ > {pidfile}; sleep 30 >/dev/null 2>&1 & echo ok"

    result = terminal_handler.execute_command(
        command, timeout_ms=2000, app_config=ISSUE_CONFIG
    )

    assert result["success"] is True, result
    assert "ok" in result["stdout"]
    pgid = int(open(pidfile, encoding="utf-8").read().strip())
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        os.killpg(pgid, 9)
        pytest.fail(f"background child of group {pgid} survived a successful call")


def test_forced_timeout_reports_the_group_kill(monkeypatch: pytest.MonkeyPatch) -> None:
    """A TimeoutExpired produces a timeout result that names the group kill."""
    calls: dict = {}

    class _FakeStream:
        def __init__(self) -> None:
            self.closed = False

        def read(self, n=-1):
            raise subprocess.TimeoutExpired("cmd", 0.2)

        def close(self) -> None:
            self.closed = True

    class _FakePopen:
        pid = 515151
        returncode = -9
        killed = False

        def __init__(self) -> None:
            self.stdout = _FakeStream()
            self.stderr = _FakeStream()

        def wait(self, timeout=None):
            if not self.killed:
                raise subprocess.TimeoutExpired("cmd", timeout)
            return 0

        def kill(self) -> None:
            self.killed = True

    fake = _FakePopen()

    def _popen(target, **kwargs):
        calls["target"] = target
        calls["kwargs"] = kwargs
        return fake

    def _killpg(pgid, sig):
        calls["pgid"] = pgid
        calls["signal"] = sig
        fake.killed = True

    monkeypatch.setattr(terminal_handler.subprocess, "Popen", _popen)
    monkeypatch.setattr(terminal_handler.os, "getpgid", lambda pid: 777777)
    monkeypatch.setattr(terminal_handler.os, "killpg", _killpg)

    result = terminal_handler.execute_command("echo hi", timeout_ms=200, app_config=ISSUE_CONFIG)

    assert calls["kwargs"]["start_new_session"] is True
    assert calls["kwargs"]["stdin"] is subprocess.DEVNULL
    assert calls["kwargs"]["env"] is not None
    assert calls["pgid"] == 777777
    assert calls["signal"] == 9  # SIGKILL
    assert result["success"] is False
    assert "timed out" in result["error"]
    assert result["timed_out"] is True
    assert result["process_group_killed"] is True
    assert result["exit_code"] == -1

    rendered = terminal_handler.generate_terminal_interface(
        {
            "_last_command": "echo hi",
            "_last_error": result["error"],
            "_last_workspace": result.get("workspace", ""),
        }
    )
    assert "process group killed" in rendered


def test_short_command_still_renders_normally() -> None:
    """Control: the allowlisted, non-shell path is unaffected."""
    result = terminal_handler.execute_command("echo ok", timeout_ms=2000, app_config=ISSUE_CONFIG)
    assert result["success"] is True
    assert result["exit_code"] == 0
    assert "ok" in result["stdout"]

    rendered = terminal_handler.generate_terminal_interface(
        {
            "_last_command": "echo ok",
            "_last_stdout": result["stdout"],
            "_last_exit_code": result["exit_code"],
            "_last_stdout_chars": result["stdout_chars"],
        }
    )
    assert "echo ok" in rendered
    assert "ok" in rendered
