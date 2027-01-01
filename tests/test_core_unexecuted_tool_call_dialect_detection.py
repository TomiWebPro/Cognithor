"""Baseline: the unexecuted-tool-call detector recognizes every advertised dialect.

A turn whose reply carries a non-JSON tool-call dialect dispatches no command;
``AgentRunner.run`` feeds one bounded corrective row back only when
``_looks_like_unexecuted_tool_call`` matches. The DSML alternative used
fullwidth vertical bars (U+FF5C) instead of ASCII ``<|DSML|``, so a model
emitting real DSML markers never matched and the loop silently declared the
goal finished instead of repairing.
"""
from __future__ import annotations

import pytest

from core.agent.runner import (
    _UNEXECUTED_TOOL_CALL_RE,
    _looks_like_unexecuted_tool_call,
)


@pytest.mark.parametrize("text", [
    '<tool_call>{"command": "tabs"}</tool_call>',
    "<tool_calls>",
    '<function_calls><invoke name="open_app"></function_calls>',
    '<execute name="open_app">',
    "<function=open_app>",
    '<|DSML|tool_calls><|DSML|invoke name="tabs">',
    '<|DSML|parameter name="x">1</|DSML|parameter>',
    # The model emits DSML with fullwidth vertical bars (U+FF5C); observed in
    # E4d2 r1 where the run was declared completed instead of repaired.
    '<\uff5cDSML\uff5c calls><\uff5cDSML\uff5c invoke name="open_app" app_id="read_from_file" />',
    '<\uff5cDSML\uff5c invoke name="execute" app_id="read_from_file" params="{\'path\': \'/tmp/x\'}" />',
    # A bare XML app call instead of DSML (Q03 mt40 r4, 2026-12-20): the run
    # ended completed with this as its final answer, no repair attempted.
    '<read_from_file app_id="read_from_file"><path>/tmp/a.md</path></read_from_file>',
    '<write_to_file app_id="write_to_file"><path>/tmp/out.txt</path></write_to_file>',
])
def test_tool_call_dialects_are_detected(text):
    assert _looks_like_unexecuted_tool_call(text)


@pytest.mark.parametrize("text", [
    "",
    "plain prose answer",
    '{"command": "tabs"}',
    "I will now open the notes tab.",
    "Summary ｜ Action Items ｜ owners",  # fullwidth bars in prose
    "The report is at <report.txt> - 598 bytes.",  # angle brackets, no app_id
])
def test_ordinary_replies_are_not_detected(text):
    assert not _looks_like_unexecuted_tool_call(text)


def test_regex_source_uses_ascii_bars_only():
    """Regression guard: no fullwidth vertical bars in the pattern."""
    assert "\uff5c" not in _UNEXECUTED_TOOL_CALL_RE.pattern
    assert "<\\|DSML\\|" in _UNEXECUTED_TOOL_CALL_RE.pattern
