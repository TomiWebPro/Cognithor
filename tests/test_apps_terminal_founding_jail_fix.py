"""Terminal founding jail guards stay closed (#069/#070/#179/#238).

These issues are done; this pins them against regression in one place:
- #069: allowlisted commands never go through a shell (argv exec).
- #070: cat/ls path operands are confined to allowed roots.
- #179: `date -f/--file` file operands are refused.
- #238: `date -r/--reference` file operands are refused (except --rfc-*).

Real handler calls only; temp roots; no network.
"""

from __future__ import annotations

from pathlib import Path

from apps.terminal import handler as terminal_handler
from apps.terminal.handler import execute_command


def test_no_shell_in_allowlisted_path_fix() -> None:
    """#069 fixed: no shell=True anywhere in the terminal execution path."""
    import inspect

    src = inspect.getsource(terminal_handler.execute_command)
    assert "shell=policy[\"allow_shell\"]" in src
    assert "shlex.split" in inspect.getsource(
        terminal_handler._validate_and_tokenize_command
    )
    policy = terminal_handler.build_policy({"mode": "safe"})
    assert policy["allow_shell"] is False


def test_cat_ls_confined_to_roots_fix(tmp_path: Path) -> None:
    """#070 fixed: out-of-jail reads denied, in-jail reads allowed."""
    jail = tmp_path / "jail"
    jail.mkdir()
    (jail / "note.txt").write_text("inside\n", encoding="utf-8")
    cfg = {"mode": "safe", "working_dir": str(jail), "fs_allow_roots": [str(jail)]}

    denied = execute_command("cat /etc/hostname", app_config=cfg)
    assert denied["success"] is False
    assert "Filesystem confinement" in denied["error"]

    ok = execute_command("cat note.txt", app_config=cfg)
    assert ok["success"] is True
    assert ok["stdout"] == "inside\n"


def test_date_file_operands_refused_fix() -> None:
    """#179/#238 fixed: -f/--file/-r/--reference refused; clock reads work."""
    policy = terminal_handler.build_policy({"mode": "safe"})
    for command in (
        "date -f /etc/hostname",
        "date --file=/etc/passwd",
        "date -r /etc/hostname",
        "date --reference=/etc/hostname",
        "date -ur /etc/hostname",
    ):
        argv, err = terminal_handler._validate_and_tokenize_command(command, policy)
        assert argv is None, command
        assert err is not None and "file operand" in err, command

    for command in ("date", "date -u", "date +%s", "date --rfc-3339=seconds"):
        argv, err = terminal_handler._validate_and_tokenize_command(command, policy)
        assert err is None, (command, err)
        assert argv is not None
