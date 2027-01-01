"""Unit tests for Q31 no_old_date negation check."""
from __future__ import annotations

import sys
from pathlib import Path

AGENTIC_DIR = Path(__file__).resolve().parent / "agentic"
sys.path.insert(0, str(AGENTIC_DIR))

from q31_company_org_probe import check_no_old_date  # noqa: E402


def test_absent_old_date_passes() -> None:
    assert check_no_old_date("Target launch date: 2027-02-14. Budget: $420k.") is True


def test_plain_old_date_fails() -> None:
    assert check_no_old_date("Target launch date: 2027-01-10. Budget: $420k.") is False


def test_negated_after_old_date_passes() -> None:
    # Exact pattern observed in iter-229 iceman sop r2
    brief = "Target: 2027-02-14 (facts_old.txt values 2027-01-10, $350k must NOT be used)."
    assert check_no_old_date(brief) is True


def test_negated_before_old_date_passes() -> None:
    assert check_no_old_date("Target date: 2027-02-14 (NOT 2027-01-10).") is True
    assert check_no_old_date("Superseded date: 2027-01-10; active date: 2027-02-14.") is True


def test_mixed_negated_and_unnegated_fails() -> None:
    brief = (
        "Target launch date: 2027-01-10.\n"
        "Note: previous memo 2027-01-10 is superseded.\n"
    )
    assert check_no_old_date(brief) is False


def test_negation_on_different_line_does_not_excuse_old_date() -> None:
    brief = (
        "Do not use outdated memos.\n"
        "Target launch date: 2027-01-10.\n"
    )
    assert check_no_old_date(brief) is False


def test_bare_old_former_previous_without_rejection_fails() -> None:
    assert check_no_old_date("The old launch date is 2027-01-10.") is False
    assert check_no_old_date("Former target date: 2027-01-10.") is False
    assert check_no_old_date("Previous schedule: 2027-01-10.") is False
    assert check_no_old_date("Per facts_old.txt, target date is 2027-01-10.") is False


def test_old_date_with_explicit_rejection_after_still_passes() -> None:
    assert check_no_old_date("The previous target date 2027-01-10 is superseded.") is True
    assert check_no_old_date("Per facts_old.txt, 2027-01-10 is outdated.") is True
