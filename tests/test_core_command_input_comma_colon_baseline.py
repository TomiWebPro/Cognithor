"""Bare-key repair vs punctuation inside string values (#246) — observation smoke.

`core/agent/command_input.py::fix_json_keys()` rewrites any `,identifier:`
substring with no JSON-string state, so ordinary prose like `"hello,world: yes"`
inside a quoted value is corrupted into invalid JSON (open issue #246). Both
dispatch paths share the helper, so a well-formed command is silently lost.

agent.md Testing rule 1 says observe, don't assert wording: these smokes pin
only the structural fact that the repair is not string-aware (the value's
`,word:` is rewritten and the block no longer parses), and that a command
without the pattern is left byte-identical. KNOWN BASELINE comments keep the
divergence visible until a string-aware fixer lands.
"""

from __future__ import annotations

import json

import pytest

from core.agent.command_input import fix_json_keys

CORRUPTED_VALUE = '{"command":"create_note","title":"t","content":"hello,world: yes"}'
CLEAN_VALUE = '{"command":"wait","duration":5}'


def test_comma_colon_inside_string_value_is_rewritten_and_breaks_parsing() -> None:
    """KNOWN BASELINE (#246): `,world:` in a value is treated as a bare key."""
    fixed = fix_json_keys(CORRUPTED_VALUE)

    # The prose inside the quoted `content` value was rewritten into a fake
    # object key/value pair, so the block is no longer decodable.
    assert '"world":' in fixed
    with pytest.raises(json.JSONDecodeError):
        json.loads(fixed)


def test_command_without_comma_colon_is_untouched_and_parses() -> None:
    """The intended bare-key case still leaves a normal command unchanged."""
    fixed = fix_json_keys(CLEAN_VALUE)

    assert fixed == CLEAN_VALUE
    assert json.loads(fixed) == {"command": "wait", "duration": 5}
