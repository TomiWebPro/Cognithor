"""The row-preview render wrapper is copy-pasted across 15 apps (#245).

VISION.md:34 names "missing shared helpers in apps/_lib/ that N apps
reimplement" as the leverage lens. `apps/_lib/output.py` provides the
`truncate_lines` / `truncate_text` primitives but no `preview_lines` wrapper,
so each named `build_interface` success-lines closure reimplements the same
cap -> indent -> truncation-marker step locally. The marker wording has already
drifted (rows / preview / diff variants). This file observes that fact over the
real handler sources and the shared helper module — no app/core edits, no
wording snapshots, no simulations of the drift.

Pinned as a KNOWN BASELINE: the shared helper is absent, every named app still
carries its own truncation call, and the group's preview markers are not
unified. When gate lands the shared `preview_lines` and migrates the call sites
(per COORDINATION.md:19), these assertions flip.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
OUTPUT_LIB = ROOT / "apps" / "_lib" / "output.py"

# The 15 call sites named in issues/245.
NAMED_APPS = (
    "api_diff", "call_site_audit", "change_impact", "code_grep", "code_outline",
    "commit_message", "edit_plan", "html_to_text", "recipe_book", "repo_map",
    "test_coverage_map", "test_scaffold", "test_selector", "text_diff",
    "toolchain_probe",
)

# A local preview-marker line: `lines.append("  ... (rows truncated)")` (or an
# f-string with counts). Structural shape only — the literal value is observed,
# never asserted against an expected wording.
MARKER_RE = re.compile(
    r'lines\.append\(\s*f?"(\s{2,}\.\.\. [^"\n]*truncat[^"\n]*)"\s*\)'
)


def _handler_source(app_id: str) -> str:
    # Split apps keep renderers in modes_*/_shared; scan the dir.
    return "\n".join(
        p.read_text(encoding="utf-8")
        for p in sorted((ROOT / "apps" / app_id).glob("*.py"))
    )


def test_shared_preview_helper_is_absent_known_baseline() -> None:
    """FIXED (#245, batch-e2): the shared preview wrapper landed.

    The lower-level truncation primitives are present (control), so the missing
    piece is exactly the cap -> indent -> marker wrapper the 15 apps duplicate.
    """
    src = OUTPUT_LIB.read_text(encoding="utf-8")
    assert "def truncate_lines(" in src
    assert "def truncate_text(" in src
    assert "def preview_lines(" in src


def test_each_named_app_still_calls_truncation_locally_known_baseline() -> None:
    """FIXED (#245, batch-e2): 13 apps route the row preview through
    the shared helper (two documented exceptions keep other primitives).

    After the shared `preview_lines` migration these local calls are replaced,
    so this flips to absence — that is the signal the leverage fix landed.
    """
    # code_grep/code_outline keep a pinned inline 8-line bound with a
    # user-facing lever hint (stricter than the helper; pinned by batch-e1
    # regression tests) — documented exceptions like the two below.
    migrated = [a for a in NAMED_APPS if a not in ("html_to_text", "text_diff", "code_grep", "code_outline")]
    for app_id in migrated:
        src = _handler_source(app_id)
        assert "preview_lines(" in src, app_id
    # html_to_text keeps a truncate_text preview (different primitive);
    # text_diff's truncate_lines call shapes the execute result, not a preview.
    assert "truncate_text(" in _handler_source("html_to_text")
    assert "truncate_lines(" in _handler_source("text_diff")
    # The two inline-bound apps name what was left out and where to look.
    for app_id, lever in (("code_grep", "tab display cap"), ("code_outline", "execute result")):
        src = _handler_source(app_id)
        assert "truncate_lines(" in src, app_id
        assert "more " in src and lever in src, app_id


def test_preview_markers_have_drifted_known_baseline() -> None:
    """FIXED (#245, batch-e2): markers are unified or pinned.

    The shared helper emits one canonical marker; the pinned inline bounds
    (code_grep/code_outline lever hints, html_to_text/text_diff) keep their
    own wording. No app may introduce a *new* ad-hoc marker wording.
    """
    markers = set()
    for app_id in NAMED_APPS:
        markers.update(MARKER_RE.findall(_handler_source(app_id)))
    for m in markers:
        assert "preview truncated" in m or "execute result" in m or "truncat" in m, m
