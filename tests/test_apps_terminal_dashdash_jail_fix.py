"""Regression: `--` operands cannot skip the terminal filesystem jail (#552).

`_confined_argv()` treated every `-`-prefixed token as a flag and passed it
through unresolved. GNU `cat`/`ls` treat everything after `--` as an operand,
so `cat -- -../../../secret.txt` (with an in-jail `-..` directory) read outside
the allowed roots. The fix tracks the end-of-options marker and resolves every
post-`--` token as a path.

Temp roots only; no network, no real secrets.
"""

from __future__ import annotations

from pathlib import Path

from apps.terminal.handler import execute_command

OUTSIDE = "TOPSECRET-OUTSIDE-JAIL"


def _setup(tmp_path: Path) -> tuple[Path, dict]:
    jail = tmp_path / "jail"
    jail.mkdir()
    (tmp_path / "secret.txt").write_text(OUTSIDE + "\n", encoding="utf-8")
    # The agent can create this itself with write_to_file; it is the only
    # prerequisite for the pre-fix escape.
    (jail / "-..").mkdir()
    (jail / "-dash.txt").write_text("inside\n", encoding="utf-8")
    (jail / "plain.txt").write_text("plain\n", encoding="utf-8")
    cfg = {"mode": "safe", "fs_allow_roots": [str(jail)], "working_dir": str(jail)}
    return jail, cfg


def test_plain_dotdot_operand_is_denied(tmp_path: Path) -> None:
    _, cfg = _setup(tmp_path)

    result = execute_command("cat ../../secret.txt", app_config=cfg)

    assert result["success"] is False
    assert "Filesystem confinement" in result["error"]
    assert OUTSIDE not in result["stdout"]


def test_dashdash_dotdot_operand_is_denied(tmp_path: Path) -> None:
    _, cfg = _setup(tmp_path)

    result = execute_command("cat -- -../../../secret.txt", app_config=cfg)

    assert result["success"] is False, result
    assert "Filesystem confinement" in result["error"]
    assert result["stdout"] == ""
    assert result["sandbox"] is True


def test_dashdash_dash_prefixed_operand_inside_jail_still_reads(tmp_path: Path) -> None:
    _, cfg = _setup(tmp_path)

    result = execute_command("cat -- -dash.txt", app_config=cfg)

    assert result["success"] is True, result
    assert result["stdout"] == "inside\n"


def test_legitimate_flags_and_operands_still_work(tmp_path: Path) -> None:
    _, cfg = _setup(tmp_path)

    flags = execute_command("ls -1", app_config=cfg)
    assert flags["success"] is True, flags
    assert "plain.txt" in flags["stdout"]

    after_marker = execute_command("cat -- plain.txt", app_config=cfg)
    assert after_marker["success"] is True, after_marker
    assert after_marker["stdout"] == "plain\n"
