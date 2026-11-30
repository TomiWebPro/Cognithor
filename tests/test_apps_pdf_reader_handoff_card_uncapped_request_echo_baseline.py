"""``pdf_reader`` and ``handoff_card`` re-render uncapped request echoes (#494).

Both renderers append model-controlled request values straight into
``request_lines``: ``pdf_reader`` echoes ``filePath`` (and ``agent_id``) and
``handoff_card`` echoes ``op`` (its ``Agent:``/``Name:`` siblings are capped at
64 chars). The only guard is ``truncate_lines(..., max_chars=10000)`` at the
end, which caps the *sum* of lines, never a single line's width — so one
~9,950-char line survives intact and is paid on every tab rebuild. The
"interface truncated" marker is appended but the surviving line is neither
shortened nor marked, so a human cannot tell what was cut.

These are KNOWN BASELINE observation smokes (agent.md rule 1: observe, don't
assert wording): pin the raw echo sites and the total-chars-only guard, then
render each interface with a >200-char sentinel and READ lengths / longest
lines — never interface wording. No app, core or ``apps/_lib/`` edits and no
issue Status flips. Capping each echoed field with ``truncate_text`` before
appending flips these pins.
"""

from __future__ import annotations

from pathlib import Path

from app_check import ROOT
from apps.handoff_card.handler import generate_handoff_card_interface
from apps.pdf_reader.handler import generate_pdf_reader_interface

LONG = "Z" * 20_000
SHORT = "z"


def _source(app_id: str) -> str:
    return (Path(ROOT) / "apps" / app_id / "handler.py").read_text(encoding="utf-8")


def _echo_lines(src: str) -> list[str]:
    return [ln for ln in src.splitlines() if "request_lines.append" in ln]


def test_pdf_reader_request_echoes_are_raw_known_baseline() -> None:
    """KNOWN BASELINE (#494): filePath/agent_id reach request_lines untrimmed."""
    src = _source("pdf_reader")
    assert 'requested = params.get("filePath", "")' in src
    assert 'f"  Requested file: {requested}"' in src
    assert 'f"  Agent: {agent}"' in src
    assert not any("truncate_text" in ln for ln in _echo_lines(src))
    assert "max_chars=10000" in src  # total chars only, not line width


def test_handoff_card_op_echo_is_raw_known_baseline() -> None:
    """KNOWN BASELINE (#494): op is the lone uncapped field in its request block."""
    src = _source("handoff_card")
    assert 'f"  Op: {params.get(\'op\')}"' in src
    assert 'f"  Agent: {agent}"' in src
    assert 'f"  Name: {_clean_str(params.get(\'name\'), 64)}"' in src
    assert not any("truncate_text" in ln for ln in _echo_lines(src))
    assert "max_chars=10000" in src


def test_pdf_reader_file_path_echo_survives_as_one_huge_line_known_baseline() -> None:
    """KNOWN BASELINE (#494): ~9,950 chars of the raw filePath survive per turn."""
    short = generate_pdf_reader_interface({"filePath": SHORT}, tab_label="t")
    long_ = generate_pdf_reader_interface({"filePath": LONG}, tab_label="t")

    assert "Z" * 9_000 in long_  # the raw sentinel is intact, not pre-capped
    assert len(long_) > len(short) + 9_000  # final total-chars cap still leaves ~10k
    assert max(len(line) for line in long_.splitlines()) > 9_000
    assert "truncated" in long_  # marker present but the kept line is unmarked


def test_handoff_card_op_echo_survives_as_one_huge_line_known_baseline() -> None:
    """KNOWN BASELINE (#494): ~9,950 chars of the raw op survive per turn."""
    short = generate_handoff_card_interface({"op": SHORT}, tab_label="t")
    long_ = generate_handoff_card_interface({"op": LONG}, tab_label="t")

    assert "Z" * 9_000 in long_
    assert len(long_) > len(short) + 9_000  # final total-chars cap still leaves ~10k
    assert max(len(line) for line in long_.splitlines()) > 9_000
    assert "truncated" in long_
