"""``api_diff`` re-renders a raw model-supplied ``op`` every turn (#496).

``generate_api_diff_interface()`` appends ``params["op"]`` to ``request_lines``
verbatim and returns ``build_interface(...)`` with no terminating
``truncate_lines()`` guard — unlike the #295/#308/#470/#473/#494 companions.
Because state is tabs, the full value persists in ``agent_open_apps.params``
and is paid on every context rebuild; ``execute`` rejecting an unknown ``op``
does not close the tab.

KNOWN BASELINE observation smokes: pin the raw echo and the missing final cap
structurally, then render with a >200-char sentinel and READ lengths / the
longest line — never interface wording. No app, core or ``apps/_lib/`` edits
and no issue Status flips. Capping ``op`` with ``truncate_text`` before the
append plus a final ``truncate_lines()`` backstop flips these pins.
"""

from __future__ import annotations

from pathlib import Path

from app_check import ROOT
from apps.api_diff.handler import generate_api_diff_interface

LONG = "Z" * 20_000
SHORT = "z"


def _source() -> str:
    return (Path(ROOT) / "apps" / "api_diff" / "handler.py").read_text(encoding="utf-8")


def test_op_echo_is_raw_and_interface_return_has_no_final_cap_known_baseline() -> None:
    """KNOWN BASELINE (#496): no truncate_text on op, no backstop on the return."""
    src = _source()

    echo_lines = [ln for ln in src.splitlines() if "Op: {op}" in ln]
    assert echo_lines
    assert not any("truncate_text" in ln for ln in echo_lines)

    assert "return build_interface(" in src
    # truncate_lines is used only for findings rows, never on the final render.
    # (batch-e2 #245 routes the call through the shared preview_lines helper.)
    tail = src[src.index("def generate_api_diff_interface"):]
    assert "truncate_lines(" in tail or "preview_lines(" in tail  # the findings preview ...
    assert "return truncate_lines(" not in tail  # ... but no final guard


def test_long_op_survives_as_one_huge_line_known_baseline() -> None:
    """KNOWN BASELINE (#496): ~20k chars of op survive intact, unbounded."""
    short = generate_api_diff_interface({"op": SHORT}, tab_label="t")
    long_ = generate_api_diff_interface({"op": LONG}, tab_label="t")

    assert "Z" * 9_000 in long_  # raw sentinel intact, not pre-capped
    assert len(long_) > len(short) + 9_000  # interface grows with the value
    assert max(len(line) for line in long_.splitlines()) > 9_000  # one huge line
    assert "truncated" not in long_  # no marker — nothing was capped at all
