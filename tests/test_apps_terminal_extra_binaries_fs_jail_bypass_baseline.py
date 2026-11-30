"""``extra_binaries`` file readers can escape the ``terminal`` jail while results still claim a sandbox (#454).

Issue #454 was filed against an in-flight tunable-allowlist rewrite that merges
operator-configured ``extra_binaries`` into the allowlist and runs
``subprocess.run(argv, shell=False, cwd=workspace)`` without confining those
binaries' path operands, while echoing ``"sandbox": policy["sandbox_filesystem"]``
in the result and tab. That rewrite is NOT in this tree: no result or tab has a
``sandbox`` field, there is no ``mode``/``extra_binaries``/``allowed_binaries``
knob, the allowlist is a fixed ``ALLOWED_BINARIES`` set, and only ``cat`` and
``ls`` (``_FS_ARG_BINARIES``) ever reach the shared path guard. The file-reading
binaries named by the issue (``head``/``tail``/``grep``/``sed``/``find``) are
not admittable at all, and ``date``'s file operands are refused separately
(#238), so the reported bypass is unreachable here.

Observation smokes, no wording snapshots: structural facts (the two-name
confinement set; absence of the tunable knobs and sandbox claim) plus real
handler calls showing an outside-root ``cat`` is confined, the issue's
``head`` config still yields a rejection, and no result carries a sandbox flag.
Pinned as a KNOWN BASELINE so a rewrite that introduces a falsified sandbox
flag flips these. No app, core or issue edits.
"""

from __future__ import annotations

import inspect

from apps.terminal import handler as terminal_handler

ISSUE_CONFIG = {"mode": "extended", "extra_binaries": "head", "sandbox_filesystem": True}
OUTSIDE_READ = "cat /etc/hostname"


def test_confinement_covers_only_two_binary_names_known_baseline() -> None:
    """KNOWN BASELINE (#454): only cat/ls operands reach the shared path guard."""
    assert terminal_handler._FS_ARG_BINARIES == {"cat", "ls"}


def test_no_tunable_allowlist_or_sandbox_claim_known_baseline() -> None:
    """KNOWN BASELINE (#454): the rewrite the issue describes is not in this tree."""
    src = inspect.getsource(terminal_handler)
    for knob in ("extra_binaries", "allowed_binaries", "sandbox_filesystem", "mode"):
        assert knob not in src
    assert '"sandbox"' not in src

    # Even when the issue's config is supplied, no result carries a sandbox claim.
    result = terminal_handler.execute_command("echo ok", app_config=ISSUE_CONFIG)
    assert "sandbox" not in result


def test_outside_root_cat_is_confined_known_baseline() -> None:
    """KNOWN BASELINE (#454): the path guard still confines cat operands."""
    result = terminal_handler.execute_command(OUTSIDE_READ)
    assert result["success"] is False
    assert result["stdout"] == ""
    assert "Filesystem confinement" in result["error"]
    assert "resolves outside allowed roots" in result["error"]

    confined, err, _cwd = terminal_handler._confined_argv(["cat", "/etc/hostname"])
    assert confined is None
    assert err is not None


def test_issue_file_readers_are_not_admittable_known_baseline() -> None:
    """KNOWN BASELINE (#454): the binaries the issue says escape the jail stay
    off the allowlist even with its config, and date's file operands are refused.
    """
    for command in (
        "head -n 1 /etc/hostname",
        "tail -n 1 /etc/hostname",
        "grep x /etc/hostname",
        "sed -n 1p /etc/hostname",
        "find /etc -name hostname",
    ):
        result = terminal_handler.execute_command(command, app_config=ISSUE_CONFIG)
        assert result["success"] is False
        assert result["stdout"] == ""
        assert "not allowed" in result["error"]
        assert "sandbox" not in result

    date_result = terminal_handler.execute_command("date -f /etc/hostname")
    assert date_result["success"] is False
    assert "not allowed" in date_result["error"]
