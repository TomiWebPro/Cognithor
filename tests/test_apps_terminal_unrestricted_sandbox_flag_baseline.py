"""Unrestricted terminal mode must not claim a jail it never applies (#425).

``sandbox_filesystem=true`` used to survive into ``mode=unrestricted`` while
every enforcement site was gated on ``allowed_binaries is not None`` — so the
result and tab reported ``sandbox=True`` for a jail that was not running. The
policy builder now forces ``sandbox`` off whenever the allowlist is absent or a
shell is enabled, and records why in ``policy_notes``. The flag is truthful:
``False`` in unrestricted/shell mode, ``True`` only when argument-level
confinement is actually applied.

Observation smokes, no wording snapshots: the exact config from the issue
driven through the real handler, plus the human-visible tab showing ``no fs
jail`` instead of a false claim.
"""

from __future__ import annotations

import inspect

from apps.terminal import handler as terminal_handler

CFG = {"mode": "unrestricted", "allow_shell": False, "sandbox_filesystem": True}
OUTSIDE = "cat /etc/passwd"


def test_build_policy_forces_sandbox_off_in_unrestricted_mode() -> None:
    """#425 fixed: the effective policy reports sandbox=False with a note."""
    policy = terminal_handler.build_policy(CFG)
    assert policy["mode"] == "unrestricted"
    assert policy["allowed_binaries"] is None
    assert policy["sandbox_filesystem"] is False
    assert any("cannot be enforced" in note for note in policy["notes"])


def test_no_falsified_sandbox_claim_is_emitted() -> None:
    """The result says sandbox=False and names why, never True."""
    result = terminal_handler.execute_command(OUTSIDE, app_config=CFG)
    assert result["sandbox"] is False
    assert any("cannot be enforced" in note for note in result["policy_notes"])
    # Unrestricted is an explicit opt-out: the read is allowed, just not jailed.
    assert result["success"] is True, result
    assert result["stdout"] != ""


def test_unrestricted_path_confinement_is_not_claimed() -> None:
    """With the jail off, cat operands are correctly left unconfined."""
    policy = terminal_handler.build_policy(CFG)
    argv, err = terminal_handler._confined_argv(["cat", "/etc/passwd"], policy, CFG, "/")
    assert err is None
    assert argv == ["cat", "/etc/passwd"]


def test_tab_interface_shows_no_fs_jail_instead_of_a_false_flag() -> None:
    """The human-visible tab states the jail is off; no bogus True."""
    src = inspect.getsource(terminal_handler.generate_terminal_interface)
    assert "no fs jail" in src

    result = terminal_handler.execute_command("echo ok", app_config=CFG)
    text = terminal_handler.generate_terminal_interface(
        {
            "_last_command": "echo ok",
            "_last_workspace": result["workspace"],
            "_last_mode": result["mode"],
            "_last_shell": result["shell"],
            "_last_sandbox": result["sandbox"],
        }
    )
    assert "Mode: unrestricted (no fs jail)" in text
    assert "sandbox" not in text.lower()
