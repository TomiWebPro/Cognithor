"""``pdf_reader`` and ``handoff_card`` must bound their request echoes (#494).

Both renderers put model-controlled request values into ``request_lines``:
``pdf_reader`` echoes ``filePath`` and ``handoff_card`` echoes ``op``. The
final ``truncate_lines(..., max_chars=10000)`` only caps the *sum* of lines, so
each field needs its own cap; these tests render each interface with a long
sentinel and check the width of what survives. The file keeps its original
name.
"""

from __future__ import annotations

from apps.handoff_card.handler import generate_handoff_card_interface
from apps.pdf_reader.handler import generate_pdf_reader_interface

LONG = "Z" * 20_000
SHORT = "z"


def _longest(text: str) -> int:
    return max(len(line) for line in text.splitlines())


def test_pdf_reader_request_echo_is_capped_and_mode_stays_visible() -> None:
    """#494: a long filePath does not push the rest of the request block away."""
    out = generate_pdf_reader_interface({"filePath": LONG, "page": 3}, tab_label="t")

    assert "Requested file: " + "Z" * 100 in out
    assert "Mode: page 3" in out
    assert "Z" * 201 not in out


def test_handoff_card_request_fields_are_all_capped() -> None:
    """#494: op is capped like its Agent:/Name: siblings."""
    out = generate_handoff_card_interface(
        {"op": LONG, "name": "N" * 20_000, "agent_id": "A" * 20_000}, tab_label="t"
    )

    assert "Z" * 100 in out
    assert "Z" * 201 not in out
    assert "N" * 65 not in out
    assert "A" * 65 not in out


def test_pdf_reader_file_path_echo_is_one_short_line() -> None:
    """#494: a 20k filePath costs about the cap, not ~10k, per turn."""
    short = generate_pdf_reader_interface({"filePath": SHORT}, tab_label="t")
    long_ = generate_pdf_reader_interface({"filePath": LONG}, tab_label="t")

    assert len(long_) < len(short) + 300
    assert _longest(long_) <= 300


def test_handoff_card_op_echo_is_one_short_line() -> None:
    """#494: a 20k op costs about the cap, not ~10k, per turn."""
    short = generate_handoff_card_interface({"op": SHORT}, tab_label="t")
    long_ = generate_handoff_card_interface({"op": LONG}, tab_label="t")

    assert len(long_) < len(short) + 300
    assert _longest(long_) <= 300
