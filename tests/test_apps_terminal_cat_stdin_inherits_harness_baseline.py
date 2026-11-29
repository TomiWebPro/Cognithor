"""terminal ``cat -`` reads the operator's stdin into the agent's result (#311).

``cat`` is allowlisted (``apps/terminal/handler.py:14``) and the arg policy
treats a bare ``-`` as a pass-through stdin marker rather than a path
(``:99-104``), so ``{"command": "cat -"}`` is reachable. The child is launched
with ``subprocess.run(..., capture_output=True, text=True, ...)`` and no
``stdin=`` (``:171-178``), so fd 0 is inherited: in the human simulator
(``python -m cli_service.server -s``) it is the operator's TTY. The captured
stdout becomes the visible result and is persisted by ``execute()``, replaying
whatever the operator types on every rebuilt turn.

Observation smokes: drive the real handler once with fd 0 redirected from a
file holding a sentinel line, and once with a recording ``subprocess.run``
stand-in, and READ the result / captured kwargs. Structural checks pin the
absent ``stdin=`` guard and the bare-``-`` pass-through. KNOWN BASELINE so an
app-local ``stdin=subprocess.DEVNULL`` fix flips these assertions. No app/core
edits and no ``apps/_lib/`` change.
"""

from __future__ import annotations

import inspect
import os
import subprocess
from types import SimpleNamespace

from apps.terminal import handler as terminal_handler

SENTINEL = "OPERATOR_SECRET_INPUT_LINE_311"


def test_control_cat_is_allowlisted_and_bare_dash_is_not_a_path() -> None:
    """Control (#311): `cat -` is reachable and `-` is not jailed as a path."""
    assert "cat" in terminal_handler.ALLOWED_BINARIES
    argv, err, _cwd = terminal_handler._confined_argv(["cat", "-"])
    assert err is None
    assert argv == ["cat", "-"]


def test_cat_dash_inherits_operator_stdin_known_baseline(tmp_path) -> None:
    """KNOWN BASELINE (#311): fd 0's sentinel line is echoed into the result."""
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
    assert SENTINEL in result["stdout"]


def test_run_standin_shows_no_stdin_argument_known_baseline(monkeypatch) -> None:
    """KNOWN BASELINE (#311): the child is launched with stdin inherited."""
    seen: dict = {}

    def fake_run(argv, **kwargs):
        seen["argv"] = argv
        seen["kwargs"] = kwargs
        return SimpleNamespace(stdout="", stderr="", returncode=0)

    monkeypatch.setattr(subprocess, "run", fake_run)

    result = terminal_handler.execute_command("cat -")

    assert seen["argv"] == ["cat", "-"]
    assert "stdin" not in seen["kwargs"]
    assert result["success"] is True


def test_source_pins_missing_stdin_guard_known_baseline() -> None:
    """KNOWN BASELINE (#311): no DEVNULL/closed stream at the call site."""
    src = inspect.getsource(terminal_handler.execute_command)
    assert "subprocess.run(" in src
    assert "capture_output=True" in src
    assert "stdin=" not in src
    assert "DEVNULL" not in src

    confined = inspect.getsource(terminal_handler._confined_argv)
    assert 'arg == "-"' in confined
