"""``allow_shell`` timeout leaves backgrounded children running past the deadline (#467).

Issue #467 was filed against an in-flight terminal rewrite whose
``allow_shell=true`` path passes the raw command string straight to
``subprocess.run(shell=True, timeout=...)`` with no ``start_new_session`` /
``killpg``, so a ``sleep N &`` descendant survives the reported timeout while
the result claims a clean stop. That rewrite is not in this tree: ``shell=False``
is hard-coded, the fixed bare-name allowlist plus the metacharacter filter
refuse ``&`` before any process starts, and no result or tab carries a
``shell`` / ``policy_notes`` / ``sandbox`` field. The underlying timeout
primitive is the same, though — ``execute_command`` still relies on
``subprocess.run(timeout=...)`` alone, never creates or kills a process group,
and its timeout result reports only a clean error with no indication that work
may still be running.

Observation smokes, no wording snapshots: structural facts (no session/group
primitives, hard-coded ``shell=False``, no survivor warning) plus real handler
calls showing the issue's background command is refused before spawn and a
forced timeout yields a clean error in both the result and the rebuilt tab.
Pinned as a KNOWN BASELINE so a group-kill fix flips these. No app/core edits.
"""

from __future__ import annotations

import inspect
import subprocess

import pytest

from app_check import ROOT  # noqa: F401  -- puts ROOT on sys.path

from apps.terminal import handler as terminal_handler

ISSUE_CONFIG = {"mode": "safe", "allow_shell": True, "max_timeout_ms": 200}
BACKGROUND = "sleep 5 & echo started"


def test_no_process_group_or_session_kill_known_baseline() -> None:
    """KNOWN BASELINE (#467): the timeout uses subprocess.run(timeout=...) only."""
    src = inspect.getsource(terminal_handler.execute_command)
    assert "subprocess.run(" in src
    assert "shell=False" in src

    # No new session and no process-group kill anywhere in the execute path.
    for primitive in ("start_new_session", "process_group", "killpg", "getpgid", "Popen"):
        assert primitive not in src

    # The module itself has no group-kill helper a fix could already be using.
    module_src = (ROOT / "apps" / "terminal" / "handler.py").read_text(encoding="utf-8")
    for primitive in ("start_new_session", "killpg", "getpgid", "os.killpg"):
        assert primitive not in module_src


def test_issue_background_command_is_refused_before_spawn_known_baseline() -> None:
    """KNOWN BASELINE (#467): shell mode is absent; '&' is refused up front."""
    result = terminal_handler.execute_command(BACKGROUND, timeout_ms=200, app_config=ISSUE_CONFIG)

    assert result["success"] is False
    assert result["stdout"] == ""
    assert "forbidden shell metacharacters" in result["error"]
    # No claim about a shell mode or about surviving children.
    assert "shell" not in result
    assert "policy_notes" not in result
    assert "sandbox" not in result


def test_forced_timeout_reports_a_clean_stop_without_survivor_warning_known_baseline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """KNOWN BASELINE (#467): a TimeoutExpired yields only a clean error."""

    def _raise_timeout(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, kwargs.get("timeout", 0.2))

    monkeypatch.setattr(subprocess, "run", _raise_timeout)
    result = terminal_handler.execute_command("echo hi", timeout_ms=200, app_config=ISSUE_CONFIG)

    assert result["success"] is False
    assert "timed out" in result["error"]
    assert "200" in result["error"]  # the advertised deadline is reported
    assert result["exit_code"] == -1
    assert result["stdout"] == "" and result["stderr"] == ""

    # Nothing in the result hints that descendants may still be alive.
    for key in result:
        assert "surviv" not in key and "child" not in key and "kill" not in key
    assert "shell" not in result
    assert "policy_notes" not in result

    # What the human sees in the tab is the same clean policy line.
    rendered = terminal_handler.generate_terminal_interface(
        {
            "_last_command": "echo hi",
            "_last_error": result["error"],
            "_last_workspace": result.get("workspace", ""),
        }
    )
    assert "Policy:" in rendered
    for word in ("surviv", "child", "kill", "still running"):
        assert word not in rendered


def test_short_command_still_renders_normally_known_baseline() -> None:
    """Control (#467): the allowlisted, non-shell path is unaffected."""
    result = terminal_handler.execute_command("echo ok", timeout_ms=2000, app_config=ISSUE_CONFIG)
    assert result["success"] is True
    assert result["exit_code"] == 0
    assert "ok" in result["stdout"]
    assert "shell" not in result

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
