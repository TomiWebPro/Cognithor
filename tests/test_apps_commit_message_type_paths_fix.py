"""Test/config-only diffs are typed test/chore, not feat (#388).

Issue #388: ``_infer_type`` checked the ``feat`` symbol/verb branch before
the path-identity checks, so a test-only or config-only diff that added a
``def`` was labelled ``feat`` in the type, header and pasted message.
Path identity now outranks content hints.
"""

from __future__ import annotations

from apps.commit_message.handler import execute_commit_message


def _diff(path: str, added: str) -> str:
    return (
        f"diff --git a/{path} b/{path}\n"
        f"--- a/{path}\n"
        f"+++ b/{path}\n"
        "@@ -0,0 +1 @@\n"
        + "".join(f"+{line}\n" for line in added.splitlines())
    )


def test_test_only_diff_with_new_symbol_is_test() -> None:
    """A tests/ diff adding a function is a test change, not a feature."""
    out = execute_commit_message({"text": _diff(
        "tests/test_lib.py", "def test_lib_behavior():\n    assert True")})
    assert out["type"] == "test"
    assert out["message"].startswith("test(")


def test_config_only_diff_with_symbol_is_chore() -> None:
    """A config-file diff adding a def is chore, not a feature."""
    out = execute_commit_message({"text": _diff("Makefile", "def helper():")})
    assert out["type"] == "chore"
    assert out["message"].startswith("chore")


def test_feature_diff_still_feat() -> None:
    """A source diff adding a symbol keeps the feat type (no regression)."""
    out = execute_commit_message({"text": _diff(
        "src/app.py", "def new_endpoint():\n    return new_route()")})
    assert out["type"] == "feat"


def test_explicit_hint_still_wins() -> None:
    """An explicit type_hint overrides inference as before."""
    out = execute_commit_message(
        {"text": _diff("tests/test_lib.py", "def test_x():"),
         "type_hint": "fix"})
    assert out["type"] == "fix"
