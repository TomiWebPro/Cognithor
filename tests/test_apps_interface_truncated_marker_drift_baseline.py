"""The "interface truncated" marker tail is copy-pasted (and already drifted) across 11 apps (#263).

VISION.md:34 names "missing shared helpers in apps/_lib/ that N apps
reimplement" as the leverage lens. `apps/_lib/output.py` owns the underlying
`truncate_lines` primitive but exposes no wrapper that applies the idempotent
interface-level marker, so each named `generate_interface` reimplements the
same guard + append step locally. Two guard spellings have already diverged
(`"[truncated" not in out` vs `"[truncated output" not in out`), so the same
conceptual signal is implemented two ways. This is the final render step of
the interface pipeline — the cost centre VISION.md:25 calls out because it is
re-rendered every turn.

Pinned as a KNOWN BASELINE over the real handler sources: the shared wrapper is
absent, all eleven apps still own their local marker step, and the group's
guards are not unified. When gate lands the shared `finalize_interface` helper
and migrates the call sites (per COORDINATION.md:19,24), these assertions flip.
Only structural facts are observed — no expected wording snapshots.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
OUTPUT_LIB = ROOT / "apps" / "_lib" / "output.py"

# The 11 call sites named in issues/263. Seven use the short guard, four
# (csv_table, image_describe, pdf_reader, workflow) the drifted long guard.
NAMED_APPS = (
    "context_audit", "data_join", "data_profile", "handoff_card",
    "plan_validate", "recipe_book", "stage_digest",
    "csv_table", "image_describe", "pdf_reader", "workflow",
)

# Structural shape of the local guard: `if was_truncated and "<needle>" not in out:`.
# The needle value is observed, never asserted against an expected wording.
GUARD_RE = re.compile(r'if was_truncated and "(\[truncated[^"\n]*)" not in out:')


def _handler_source(app_id: str) -> str:
    return (ROOT / "apps" / app_id / "handler.py").read_text(encoding="utf-8")


def test_shared_finalize_interface_helper_is_absent_known_baseline() -> None:
    """KNOWN BASELINE (#263): no shared marker wrapper exists in the lib.

    The lower-level truncation primitives are present (control), so the missing
    piece is exactly the idempotent marker step the 11 apps duplicate.
    """
    src = OUTPUT_LIB.read_text(encoding="utf-8")
    assert "def truncate_lines(" in src
    assert "def truncate_text(" in src
    assert "def finalize_interface(" not in src


@pytest.mark.parametrize("app_id", NAMED_APPS)
def test_each_named_app_owns_its_marker_step_known_baseline(app_id: str) -> None:
    """KNOWN BASELINE (#263): every named app still renders the marker locally.

    After the shared `finalize_interface` migration this local guard+append is
    replaced by one helper call, so this flips to absence — the leverage signal.
    """
    src = _handler_source(app_id)
    assert "truncate_lines(" in src, app_id
    assert GUARD_RE.search(src), app_id
    assert "(interface truncated" in src, app_id


def test_marker_guards_have_drifted_known_baseline() -> None:
    """KNOWN BASELINE (#263): the copies' guards are not unified.

    Only the *count* of distinct guard needles is asserted (>=2), never any
    particular spelling. A shared helper with one canonical guard collapses the
    set to a single value and flips this assertion.
    """
    needles = set()
    for app_id in NAMED_APPS:
        needles.update(GUARD_RE.findall(_handler_source(app_id)))
    assert len(needles) >= 2
