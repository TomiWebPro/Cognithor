"""Exact-path allowlisting must not reopen the `date -f/-r` jail escape (#424).

``allowed_binaries`` accepts an absolute path, so a rewrite that keyed the
``date`` file-operand guard on the raw first token (``first == "date"``) would
admit ``/usr/bin/date -f /etc/hostname`` while skipping the guard. The guard is
keyed on ``os.path.basename(argv[0])``, so both the bare and the path-qualified
form are refused while the filesystem jail is on.

Observation smokes, no wording snapshots: structural facts (path-prefix
rejection precedes the allowlist; the guard uses the basename) plus real
executes for both forms with the exact config from the issue, and a control
showing a path-qualified ``date`` without a file operand still runs.
"""

from __future__ import annotations

import inspect

from apps.terminal import handler as terminal_handler

PATH_QUALIFIED = "/usr/bin/date -f /etc/hostname"
BARE = "date -f /etc/hostname"
CFG = {"mode": "safe", "allowed_binaries": "/usr/bin/date"}


def test_path_prefix_rejection_precedes_exact_path_allowlisting() -> None:
    """A path-qualified binary is refused unless exactly allowlisted."""
    src = inspect.getsource(terminal_handler._validate_and_tokenize_command)
    prefix_guard = 'if "/" in first or first.startswith("."):'
    assert prefix_guard in src
    # The generic path rejection happens before any allowlist check can run.
    assert src.index(prefix_guard) < src.index("if first not in allowed:")

    argv, err = terminal_handler._validate_and_tokenize_command(
        PATH_QUALIFIED, terminal_handler.build_policy(CFG)
    )
    assert argv is None
    assert err is not None
    assert "file operand" in err


def test_date_file_operand_guard_is_keyed_on_the_bare_name() -> None:
    """The guard compares the basename, so an exact path cannot skip it."""
    src = inspect.getsource(terminal_handler._validate_and_tokenize_command)
    assert "binary_name = os.path.basename(argv[0])" in src
    assert 'binary_name == "date" and _date_reads_file_operand(argv)' in src
    assert "first == \"date\"" not in src

    # The detector recognizes both spellings.
    assert terminal_handler._date_reads_file_operand(
        ["/usr/bin/date", "-f", "/etc/hostname"]
    ) is True

    argv, err = terminal_handler._validate_and_tokenize_command(
        BARE, terminal_handler.build_policy({"mode": "safe"})
    )
    assert argv is None
    assert err is not None
    assert "file operand" in err


def test_reported_escape_is_refused_with_the_issue_config() -> None:
    """Neither form reads /etc/hostname with the issue's exact config."""
    path_result = terminal_handler.execute_command(PATH_QUALIFIED, app_config=CFG)
    assert path_result["success"] is False
    assert path_result["stdout"] == ""
    assert "file operand" in path_result["error"]

    bare_result = terminal_handler.execute_command(BARE, app_config={"mode": "safe"})
    assert bare_result["success"] is False
    assert bare_result["stdout"] == ""
    assert "file operand" in bare_result["error"]


def test_path_qualified_date_without_a_file_operand_still_runs() -> None:
    """Control: exact-path allowlisting keeps legitimate clock reads working."""
    result = terminal_handler.execute_command("/usr/bin/date +%Y", app_config=CFG)
    assert result["success"] is True, result
    assert result["exit_code"] == 0
    assert result["stdout"].strip().isdigit()
