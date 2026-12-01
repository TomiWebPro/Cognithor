"""terminal ``cat -`` must never read the operator's stdin (#311).

``cat`` is allowlisted and a bare ``-`` is a pass-through stdin marker rather
than a jailed path, so ``{"command": "cat -"}`` is reachable. The fix launches
every child with ``stdin=subprocess.DEVNULL``, so the simulator's TTY (or the
service's fd 0) is never captured into the result or replayed from the tab.

Observation smokes: drive the real handler with fd 0 redirected from a file
holding a sentinel line (READ the result), and pin the ``DEVNULL`` argument at
the spawn site. No app/core edits beyond the terminal handler.
"""

from __future__ import annotations

import inspect
import os
import tempfile
from pathlib import Path

from apps.terminal import handler as terminal_handler

SENTINEL = "OPERATOR_SECRET_INPUT_LINE_311"


def test_control_cat_is_allowlisted_and_bare_dash_is_not_a_path() -> None:
    """Control (#311): `cat -` is reachable and `-` is not jailed as a path."""
    policy = terminal_handler.build_policy({})
    assert "cat" in terminal_handler.DEFAULT_ALLOWED_BINARIES

    root = tempfile.mkdtemp()
    try:
        argv, err = terminal_handler._confined_argv(["cat", "-"], policy, None, root)
        assert err is None
        assert argv == ["cat", "-"]
    finally:
        os.rmdir(root)


def test_cat_dash_does_not_read_operator_stdin(tmp_path: Path) -> None:
    """#311 fixed: fd 0's sentinel line never reaches the result."""
    source = tmp_path / "operator-stdin.txt"
    source.write_text(SENTINEL + "\n", encoding="utf-8")

    saved_fd = os.dup(0)
    try:
        with open(source, "rb") as handle:
            os.dup2(handle.fileno(), 0)
            result = terminal_handler.execute_command("cat -", timeout_ms=2000)
    finally:
        os.dup2(saved_fd, 0)
        os.close(saved_fd)

    assert result["success"] is True
    assert result["exit_code"] == 0
    assert result["stdout"] == ""
    assert SENTINEL not in result["stdout"]
    assert SENTINEL not in result["stderr"]


def test_source_pins_the_devnull_stdin_guard() -> None:
    """#311 fixed: the spawn site passes /dev/null, not inherited fd 0."""
    src = inspect.getsource(terminal_handler.execute_command)
    assert "subprocess.Popen(" in src
    assert "stdin=subprocess.DEVNULL" in src
    assert "start_new_session=True" in src
