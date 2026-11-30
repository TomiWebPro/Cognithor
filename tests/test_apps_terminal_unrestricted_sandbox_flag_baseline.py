"""Unrestricted terminal mode must not claim a jail it never applies (#425).

Issue #425 was filed against an in-flight terminal rewrite whose policy builder
keeps ``sandbox_filesystem=true`` in ``mode=unrestricted`` while every
enforcement site is gated on ``allowed_binaries is not None`` — so the result
and tab report ``sandbox=True`` for a jail that is not running. That policy
builder is not in this tree: ``app_config`` only feeds the shared path guard
via ``get_allowed_roots``, no result ever carries a ``sandbox`` field, and
``cat`` operands are confined regardless of ``mode``.

Observation smokes, no wording snapshots: structural facts (no sandbox claim
in the execute path or the tab renderer) plus the exact config from the issue
driven through the real handler — an outside-root read is refused by the path
guard and an in-root read is resolved against the workspace. Pinned as a KNOWN
BASELINE so a rewrite that introduces a truthful-or-falsified sandbox flag
flips these. No app, core or issue edits.
"""

from __future__ import annotations

import inspect

from apps.terminal import handler as terminal_handler

CFG = {"mode": "unrestricted", "allow_shell": False, "sandbox_filesystem": True}
OUTSIDE = "cat /etc/passwd"


def test_no_sandbox_claim_is_emitted_known_baseline() -> None:
    """KNOWN BASELINE (#425): neither the result nor the code claims a jail."""
    src = inspect.getsource(terminal_handler.execute_command)
    assert '"sandbox"' not in src
    assert "policy_notes" not in src

    result = terminal_handler.execute_command(OUTSIDE, app_config=CFG)
    assert "sandbox" not in result
    assert "policy_notes" not in result


def test_unrestricted_config_does_not_disable_path_confinement_known_baseline() -> None:
    """KNOWN BASELINE (#425): the shared guard still confines cat operands."""
    result = terminal_handler.execute_command(OUTSIDE, app_config=CFG)
    assert result["success"] is False
    assert result["stdout"] == ""
    assert "Filesystem confinement" in result["error"]
    assert "resolves outside allowed roots" in result["error"]

    confined, err, cwd = terminal_handler._confined_argv(["cat", "agent.md"], CFG)
    assert err is None
    assert confined == ["cat", cwd + "/agent.md"]


def test_tab_interface_shows_refusal_without_a_sandbox_flag_known_baseline() -> None:
    """KNOWN BASELINE (#425): the human-visible tab shows the policy, not a flag."""
    src = inspect.getsource(terminal_handler.generate_terminal_interface)
    assert "sandbox" not in src
    assert "no fs jail" not in src

    result = terminal_handler.execute_command(OUTSIDE, app_config=CFG)
    text = terminal_handler.generate_terminal_interface(
        {
            "_last_command": OUTSIDE,
            "_last_error": result["error"],
            "_last_workspace": result["workspace"],
        }
    )
    assert "Policy:" in text
    assert "Workspace:" in text
    assert "sandbox" not in text.lower()
