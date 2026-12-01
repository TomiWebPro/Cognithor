"""``api_diff`` re-renders a raw model-supplied ``op`` every turn (#496).

``generate_api_diff_interface()`` appends ``params["op"]`` to ``request_lines``
verbatim and returns ``build_interface(...)`` with no terminating
``truncate_lines()`` guard — unlike the #295/#308/#470/#473/#494 companions.
Because state is tabs, the full value persists in ``agent_open_apps.params``
and is paid on every context rebuild; ``execute`` rejecting an unknown ``op``
does not close the tab.

FIXED observation smokes: pin the capped echo and the final backstop
structurally, then render with a >200-char sentinel and READ lengths / the
longest line — never interface wording.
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
    """FIXED (#496): op echo is capped, final backstop is in place."""
    src = _source()

    echo_lines = [ln for ln in src.splitlines() if "Op:" in ln and "truncate_text" in ln]
    assert echo_lines

    tail = src[src.index("def generate_api_diff_interface"):]
    assert "out, _, _, _ = truncate_lines(rendered" in tail  # final guard


def test_long_op_survives_as_one_huge_line_known_baseline() -> None:
    """FIXED (#496): ~20k chars of op are capped with a visible marker."""
    short = generate_api_diff_interface({"op": SHORT}, tab_label="t")
    long_ = generate_api_diff_interface({"op": LONG}, tab_label="t")

    assert "Z" * 9_000 not in long_  # sentinel capped, not intact
    assert max(len(line) for line in long_.splitlines()) <= 8_000  # no huge line
    assert "truncated" in long_ or "..." in long_  # visible cap marker
