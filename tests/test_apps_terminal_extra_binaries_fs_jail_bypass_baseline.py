"""``extra_binaries`` file readers must not escape the terminal jail (#454).

The tunable allowlist merges ``extra_binaries`` into the allowed set while the
result reports ``sandbox=true``. Confinement used to cover only ``cat``/``ls``,
so ``head``/``tail``/``grep``/``sed``/``find`` passed path operands straight to
the child. ``_PATH_ARG_BINARIES`` now covers those readers: every path-like
token is resolved through the shared jail, an unknown binary carrying a
path-like token is refused (fail closed), and an option that embeds a path is
refused outright. The sandbox flag is therefore only ever claimed for a call
whose file arguments were actually confined.

Observation smokes against temp roots and the real handler; no network.
"""

from __future__ import annotations

from pathlib import Path

from apps.terminal import handler as terminal_handler

ISSUE_CONFIG = {"mode": "extended", "extra_binaries": "head", "sandbox_filesystem": True}
OUTSIDE_READ = "cat /etc/hostname"
FILE_READERS = ("cat", "ls", "head", "tail", "grep", "sed", "find", "awk", "wc", "jq")


def _jail(tmp_path: Path) -> dict:
    jail = tmp_path / "jail"
    jail.mkdir()
    (jail / "inside.txt").write_text("inside\n", encoding="utf-8")
    return {"fs_allow_roots": [str(jail)], "working_dir": str(jail)}


def test_confinement_covers_the_path_taking_binaries() -> None:
    """#454 fixed: the jail covers the file readers, not only cat/ls."""
    for name in FILE_READERS:
        assert name in terminal_handler._PATH_ARG_BINARIES, name


def test_outside_root_cat_is_confined(tmp_path: Path) -> None:
    """The path guard still confines a default-allowlist ``cat`` operand."""
    result = terminal_handler.execute_command(OUTSIDE_READ)
    assert result["success"] is False
    assert result["stdout"] == ""
    assert "Filesystem confinement" in result["error"]
    assert "resolves outside allowed roots" in result["error"]

    policy = terminal_handler.build_policy({})
    confined, err = terminal_handler._confined_argv(
        ["cat", "/etc/hostname"], policy, None, str(tmp_path)
    )
    assert confined is None
    assert err is not None


def test_extra_binaries_head_cannot_read_outside_the_jail(tmp_path: Path) -> None:
    """The issue's exact config is refused before the child can read /etc."""
    result = terminal_handler.execute_command(
        "head -n 1 /etc/hostname", app_config=ISSUE_CONFIG
    )
    assert result["success"] is False
    assert result["stdout"] == ""
    assert "Filesystem confinement" in result["error"]
    assert "resolves outside allowed roots" in result["error"]


def test_extra_binaries_head_still_reads_a_jailed_file(tmp_path: Path) -> None:
    """Control: a path inside the allowed root is resolved and read normally."""
    cfg = {"mode": "extended", "extra_binaries": "head, grep, sed", **_jail(tmp_path)}
    head = terminal_handler.execute_command("head -n 1 inside.txt", app_config=cfg)
    assert head["success"] is True, head
    assert head["stdout"] == "inside\n"
    assert head["sandbox"] is True

    sed = terminal_handler.execute_command("sed -n 1p inside.txt", app_config=cfg)
    assert sed["success"] is True, sed
    assert sed["stdout"] == "inside\n"


def test_unknown_binary_with_a_path_operand_fails_closed(tmp_path: Path) -> None:
    """A binary outside the confinement table cannot carry an unjailed path."""
    cfg = {"mode": "extended", "extra_binaries": "curl", **_jail(tmp_path)}
    for command in ("curl /etc/hostname", "curl file:///etc/passwd"):
        result = terminal_handler.execute_command(command, app_config=cfg)
        assert result["success"] is False, (command, result)
        assert result["stdout"] == ""
        assert "cannot inspect path arguments" in result["error"]


def test_option_embedded_path_is_refused(tmp_path: Path) -> None:
    """`--file=/etc/hostname` cannot smuggle a path past the option filter."""
    cfg = {"mode": "extended", "extra_binaries": "grep", **_jail(tmp_path)}
    result = terminal_handler.execute_command(
        "grep --file=/etc/hostname inside.txt", app_config=cfg
    )
    assert result["success"] is False
    assert result["stdout"] == ""
    assert "embeds a path" in result["error"]


def test_issue_file_readers_keep_the_jail_and_report_it() -> None:
    """The issue's readers are either jailed or denied; no silent escape."""
    for command in (
        "head -n 1 /etc/hostname",
        "tail -n 1 /etc/hostname",
        "grep x /etc/hostname",
        "sed -n 1p /etc/hostname",
        "find /etc -name hostname",
    ):
        result = terminal_handler.execute_command(command, app_config=ISSUE_CONFIG)
        assert result["success"] is False, (command, result)
        assert result["stdout"] == ""
        assert "not allowed" in result["error"] or "Filesystem confinement" in result["error"]

    date_result = terminal_handler.execute_command("date -f /etc/hostname")
    assert date_result["success"] is False
    assert "file operand" in date_result["error"]
