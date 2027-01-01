"""Bare-key repair leaves punctuation inside string values alone (#246).

`core/agent/command_input.py::fix_json_keys()` is shared by both dispatch
paths. It used to rewrite any `,identifier:` substring, so ordinary prose like
`"hello,world: yes"` inside a quoted value became invalid JSON and the command
was silently lost. The rewrite is now string-aware. The file keeps its original
name.

agent.md Testing rule 1 says observe, don't assert wording: structural facts
only.
"""

from __future__ import annotations

import json

from core.agent.command_input import fix_json_keys

CORRUPTED_VALUE = '{"command":"create_note","title":"t","content":"hello,world: yes"}'
CLEAN_VALUE = '{"command":"wait","duration":5}'


def test_comma_colon_inside_string_value_is_left_alone() -> None:
    """#246: `,world:` inside a value is prose, not a bare key."""
    fixed = fix_json_keys(CORRUPTED_VALUE)

    assert fixed == CORRUPTED_VALUE
    assert json.loads(fixed)["content"] == "hello,world: yes"


def test_bare_keys_outside_strings_are_still_repaired() -> None:
    """#246: string awareness did not switch the repair off."""
    fixed = fix_json_keys('{command:"wait",duration:5}')

    assert json.loads(fixed) == {"command": "wait", "duration": 5}


def test_command_without_comma_colon_is_untouched_and_parses() -> None:
    """The intended bare-key case still leaves a normal command unchanged."""
    fixed = fix_json_keys(CLEAN_VALUE)

    assert fixed == CLEAN_VALUE
    assert json.loads(fixed) == {"command": "wait", "duration": 5}
