"""Unit regressions for batch G shared-helper fixes (#246, #254, #257).

No services, no DB: pure functions on the shared input-normalizer, the
``apps/_lib`` cap primitive, and the context-window renderer.
"""

from __future__ import annotations

import json

import pytest

from apps._lib.output import truncate_lines, truncate_text
from core.agent.command_input import (
    clamp_note_lifetime,
    fix_json_keys,
    parse_json_block,
    truncate_note_title,
)
from core.context_window.handler import ContextWindowHandler


def test_fix_json_keys_ignores_comma_colon_inside_strings() -> None:
    """Issue #246: prose punctuation must not be rewritten as a key."""
    raw = '{"command":"create_note","title":"t","content":"hello,world: yes"}'
    assert fix_json_keys(raw) == raw
    assert json.loads(fix_json_keys(raw))["content"] == "hello,world: yes"


def test_fix_json_keys_still_quotes_bare_keys() -> None:
    """The intended shorthand keeps working outside strings."""
    assert json.loads(fix_json_keys('{command: "wait", duration: 5}')) == {
        "command": "wait", "duration": 5}


def test_fix_json_keys_mixed_string_and_bare_key() -> None:
    raw = '{command: "create_note", "content": "met,alice: at 3pm"}'
    assert json.loads(fix_json_keys(raw)) == {
        "command": "create_note", "content": "met,alice: at 3pm"}


def test_parse_json_block_embedded_command_with_prose_punctuation() -> None:
    """The production wire form decodes; nothing is dropped or misparsed."""
    text = 'please do it {"command":"write_diary","content":"met,alice: at 3pm"} thanks'
    obj, end = parse_json_block(text, text.index("{"), fix_keys=True)
    assert obj["content"] == "met,alice: at 3pm"
    assert end == text.index("}") + 1


@pytest.mark.parametrize("max_chars,marker", [
    (40, "\n... [truncated]"), (300, "..."), (1200, ""), (4000, "\n... [truncated]"),
])
def test_truncate_text_honors_max_chars(max_chars: int, marker: str) -> None:
    """Issue #254: the suffix is budgeted, not appended past the cap."""
    out, truncated, total = truncate_text("x" * 100000, max_chars=max_chars, marker=marker)
    assert truncated is True and total == 100000
    assert len(out) <= max_chars
    assert "more chars" in out


def test_truncate_text_short_passthrough_unchanged() -> None:
    out, truncated, total = truncate_text("short", max_chars=40)
    assert (out, truncated, total) == ("short", False, 5)


def test_truncate_lines_char_cap_honored() -> None:
    """The lines helper inherits the fixed arithmetic."""
    out, truncated, _, _ = truncate_lines("y\n" * 5000, max_lines=200, max_chars=8000)
    assert truncated is True
    assert len(out) <= 8000 + len("\n... [truncated output: 5000 lines, 10000 chars total]")


def test_context_window_handler_coerces_non_numeric_params() -> None:
    """Issue #257: a poisoned tab renders a bounded line, never raises."""
    handler = ContextWindowHandler()
    for params in ({"used_tokens": "abc", "max_tokens": 4096},
                   {"used_tokens": 10, "max_tokens": None},
                   {"used_tokens": "NaN", "max_tokens": "Infinity"},
                   {"used_tokens": None, "max_tokens": "0"}):
        text = handler.generate_interface(dict(params))
        assert "Tokens:" in text and "Usage:" in text


def test_context_window_handler_valid_values_unchanged() -> None:
    text = ContextWindowHandler().generate_interface(
        {"used_tokens": 2048, "max_tokens": 4096})
    assert "2,048 / 4,096" in text
    assert "50.0% full" in text


def test_truncate_note_title_cap_and_marker() -> None:
    """Issue #251: titles bound like tab labels with an explicit marker."""
    assert truncate_note_title("short") == "short"
    capped = truncate_note_title("T" * 100000)
    assert len(capped) <= 120
    assert capped.endswith("... [truncated]")


def test_clamp_note_lifetime_ceiling_and_fallback() -> None:
    """Issue #258: immortal lifetimes clamp; garbage falls back."""
    assert clamp_note_lifetime(10**9) == 100000
    assert clamp_note_lifetime(50) == 50
    assert clamp_note_lifetime("bogus") == 100000
    assert clamp_note_lifetime(None, default=7) == 7
