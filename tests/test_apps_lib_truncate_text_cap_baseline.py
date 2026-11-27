"""Shared truncate_text() overshoots its declared cap (#254) — observation smoke.

``apps/_lib/output.py::truncate_text`` reserves room for ``marker`` but not for
the unconditionally appended ``" (N more chars)"`` suffix, so every capped
field comes back ~19 chars too long. As the shared cap primitive, its surplus
is inherited by ``truncate_lines`` and ``compact_for_past_action`` and re-paid
into the rebuilt context on every turn (open issue #254).

agent.md Testing rule 1 says observe, don't assert wording: these smokes pin
only the structural fact that a capped string exceeds the declared budget and
that the short/fast paths stay byte-identical. The overshoot is a KNOWN BASELINE
so the gate's ``apps/_lib`` fix can flip it to ``<= max_chars``.
"""

from __future__ import annotations

import pytest

from apps._lib.output import truncate_lines, truncate_text

LONG = "x" * 100000
CAP_CASES = [
    (40, "\n... [truncated]"),
    (300, "..."),
    (1200, ""),
    (4000, "\n... [truncated]"),
]


@pytest.mark.parametrize("max_chars,marker", CAP_CASES,
                         ids=[str(max_chars) for max_chars, _ in CAP_CASES])
def test_capped_text_exceeds_declared_budget(max_chars: int, marker: str) -> None:
    """KNOWN BASELINE (#254): the unbudgeted suffix pushes len(out) over the cap."""
    out, was_truncated, total = truncate_text(
        LONG, max_chars=max_chars, marker=marker)

    assert was_truncated is True
    assert total == len(LONG)
    assert marker in out
    # Structural fact, not wording: the returned field violates its own cap.
    # A cap-aware fix in apps/_lib should make this `<= max_chars`.
    assert len(out) > max_chars


def test_short_and_missing_text_keep_fast_path() -> None:
    """Control: no-cap fast paths stay byte-identical and unflagged."""
    assert truncate_text(None) == ("", False, 0)
    assert truncate_text("short", max_chars=40) == ("short", False, 5)


def test_truncate_lines_inherits_char_cap_overshoot() -> None:
    """KNOWN BASELINE (#254): truncate_lines inherits the same char-cap surplus."""
    out, was_truncated, total_lines, total_chars = truncate_lines(
        LONG, max_lines=1, max_chars=40)

    assert was_truncated is True
    assert total_lines == 1
    assert total_chars == len(LONG)
    assert len(out) > 40
