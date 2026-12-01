"""Three apps reimplement the unified-diff parser and disagree on file boundaries (#491).

VISION.md:34-36 names "missing shared helpers in ``apps/_lib/`` that N apps
reimplement" as the leverage lens. ``code_gate``, ``commit_message`` and
``patch_apply`` each hand-roll ``splitlines`` -> file header -> hunk -> line
classification. ``apps/_lib/`` owns only ``fs.py`` / ``interface.py`` /
``output.py`` / ``path_guard.py`` — no diff helper, and no
``proposals/_lib-requests.md`` request for one.

The copies have already drifted on a concrete boundary: a hunk-body added line
whose text starts with ``++ `` is rendered as ``+++ ...``. ``code_gate`` and
``commit_message`` match ``+++ `` against *every* line with no hunk-state guard
and invent a phantom file; ``patch_apply`` correctly keeps it as added text.
In ``code_gate`` the phantom ``tests/stub.py`` path also flips ``test_touched``
and silently downgrades a ``signature_change`` finding from high to medium.

These are KNOWN BASELINE observation smokes (agent.md rule 1: observe, don't
assert wording): pin the absent helper, each local parser, and call the three
parsers on the *same* crafted diff to observe the divergence. No app/core/_lib
edits and no issue Status flips. Landing a gate-owned shared iterator with one
boundary contract flips these pins.
"""

from __future__ import annotations

import ast
import importlib.util
import sys
from pathlib import Path

import pytest

from app_check import ROOT

LIB = ROOT / "apps" / "_lib"

# Same diff fed to all three parsers: ``+++ b/evil.py`` is an added hunk line,
# not a file header (the real `+++ b/x.py` header is on line 2).
DIFF = (
    "--- a/x.py\n"
    "+++ b/x.py\n"
    "@@ -1,2 +1,3 @@\n"
    " context\n"
    "-removed\n"
    "+++ b/evil.py\n"
)

# A signature change plus a phantom ``tests/stub.py`` hunk-body line.
TEST_PATH_DIFF = (
    "--- a/x.py\n"
    "+++ b/x.py\n"
    "@@ -1,1 +1,1 @@\n"
    "-def f(a):\n"
    "+def f(a, b):\n"
    "+++ b/tests/stub.py\n"
)

CLEAN_DIFF = (
    "--- a/x.py\n"
    "+++ b/x.py\n"
    "@@ -1,1 +1,1 @@\n"
    "-def f(a):\n"
    "+def f(a, b):\n"
)

LOCAL_PARSERS = {
    "code_gate": "parse_diff",
    "commit_message": "parse_diff",
    "patch_apply": "_parse_diff",
}


def _load_handler_module(app_id: str):
    """Load the real handler module so its parser can be observed directly."""
    path = ROOT / "apps" / app_id / "handler.py"
    assert path.exists(), f"missing apps/{app_id}/handler.py"
    name = f"_baseline491_{app_id}_handler"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _src(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def test_no_shared_diff_helper_in_lib_known_baseline() -> None:
    """FIXED (#491, batch-e2): the shared boundary contract landed as
    ``apps/_lib/diff.py`` with ``iter_diff`` / ``iter_diff_events``."""
    assert (LIB / "diff.py").exists()
    lib_src = "\n".join(_src(p) for p in LIB.glob("*.py"))
    for token in ("def iter_diff(", "def iter_diff_events("):
        assert token in lib_src, token


def test_three_handlers_carry_local_diff_parsers_known_baseline() -> None:
    """KNOWN BASELINE (#491): each app owns its own parser function."""
    for app_id, fn_name in LOCAL_PARSERS.items():
        tree = ast.parse(_src(ROOT / "apps" / app_id / "handler.py"))
        found = [
            n for n in ast.walk(tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == fn_name
        ]
        assert found, (app_id, fn_name)


def test_hunk_body_plus_plus_line_invents_a_phantom_file_in_two_apps_known_baseline() -> None:
    """FIXED (#491, batch-e2): the hunk-body ``+++ `` line is added text in
    all three apps — no phantom file anywhere."""
    code_gate = _load_handler_module("code_gate")
    commit_message = _load_handler_module("commit_message")
    patch_apply = _load_handler_module("patch_apply")

    gate = code_gate.parse_diff(DIFF)
    assert gate["paths"] == ["x.py"]

    files, hunks, _symbols, _verbs = commit_message.parse_diff(DIFF)
    assert [f["path"] for f in files] == ["x.py"]
    assert hunks == 1  # only the one real hunk

    parsed, error, truncated = patch_apply._parse_diff(DIFF, 1, 5, 40)
    assert error == "" and truncated is False
    assert [(f["old"], f["new"]) for f in parsed] == [("a/x.py", "b/x.py")]
    hunk = parsed[0]["hunks"][0]
    assert "++ b/evil.py" in hunk["new_text"]  # added text, not a file header
    assert hunk["added"] == 1


def test_phantom_test_path_downgrades_signature_change_known_baseline() -> None:
    """FIXED (#491, batch-e2): no phantom test path is invented, so the
    ``signature_change`` finding is no longer weakened."""
    code_gate = _load_handler_module("code_gate")

    clean = code_gate.parse_diff(CLEAN_DIFF)
    assert clean["test_touched"] is False
    clean_findings = code_gate.scan_diff(clean, None, 10, 240)["findings"]
    assert [f["severity"] for f in clean_findings] == ["high"]

    seeded = code_gate.parse_diff(TEST_PATH_DIFF)
    assert seeded["test_touched"] is False
    assert seeded["paths"] == ["x.py"]
    seeded_findings = code_gate.scan_diff(seeded, None, 10, 240)["findings"]
    assert [f["severity"] for f in seeded_findings] == ["high"]
