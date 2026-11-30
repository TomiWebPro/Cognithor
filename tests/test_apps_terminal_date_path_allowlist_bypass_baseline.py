"""Exact-path allowlisting must not reopen the `date -f/-r` jail escape (#424).

Issue #424 was filed against an in-flight terminal rewrite in which
``allowed_binaries`` accepts an absolute path and the ``date`` file-operand
guard is keyed on the raw first token (``first == "date"``), so
``/usr/bin/date -f /etc/hostname`` is allowlisted while skipping the guard.
That rewrite is not present in this tree: ``_validate_and_tokenize_command``
rejects every path-qualified binary *before* consulting the allowlist, and
then applies the bare-name date guard. Both forms of the reported escape are
therefore refused here.

Observation smokes, no wording snapshots: structural facts (the path-prefix
rejection precedes the allowlist; the guard is keyed on the bare name while
``_date_reads_file_operand`` still recognizes the path-qualified form) plus one
real execute per form, with the exact config from the issue. Pinned as a KNOWN
BASELINE — the tests flip if exact-path allowlisting lands without carrying the
basename guard over. No app, core or issue edits.
"""

from __future__ import annotations

import inspect

from apps.terminal import handler as terminal_handler

PATH_QUALIFIED = "/usr/bin/date -f /etc/hostname"
BARE = "date -f /etc/hostname"
CFG = {"mode": "safe", "allowed_binaries": "/usr/bin/date"}


def test_path_prefix_rejection_precedes_exact_path_allowlisting_known_baseline() -> None:
    """KNOWN BASELINE (#424): a path-qualified binary is refused up front."""
    src = inspect.getsource(terminal_handler._validate_and_tokenize_command)
    prefix_guard = 'if "/" in first or first.startswith("."):'
    assert prefix_guard in src
    # The generic path rejection happens before any allowlist check can run.
    assert src.index(prefix_guard) < src.index("if first not in ALLOWED_BINARIES")

    argv, err = terminal_handler._validate_and_tokenize_command(PATH_QUALIFIED)
    assert argv is None
    assert err is not None


def test_date_file_operand_guard_is_keyed_on_the_bare_name_known_baseline() -> None:
    """KNOWN BASELINE (#424): the guard compares the raw first token."""
    src = inspect.getsource(terminal_handler._validate_and_tokenize_command)
    assert 'if first == "date" and _date_reads_file_operand(argv):' in src
    # The detector would still recognize a path-qualified `date -f`; the
    # raw-name comparison is the only reason the guard would not be reached
    # in a rewrite that permits absolute-path binaries.
    assert terminal_handler._date_reads_file_operand(
        ["/usr/bin/date", "-f", "/etc/hostname"]
    ) is True

    argv, err = terminal_handler._validate_and_tokenize_command(BARE)
    assert argv is None
    assert err is not None


def test_reported_escape_is_refused_with_the_issue_config_known_baseline() -> None:
    """KNOWN BASELINE (#424): neither form reads /etc/hostname with CFG."""
    path_result = terminal_handler.execute_command(PATH_QUALIFIED, app_config=CFG)
    assert path_result["success"] is False
    assert path_result["stdout"] == ""
    assert "without path prefixes" in path_result["error"]

    bare_result = terminal_handler.execute_command(BARE, app_config={"mode": "safe"})
    assert bare_result["success"] is False
    assert bare_result["stdout"] == ""
    assert "file operand" in bare_result["error"]
