"""Inline usage examples must be safe to copy (Q33/Q40).

Models copy the example shown in an unexecuted tab almost verbatim: 17 of 18
runs reused its literal numbers, and one example with wrong argument names
raised errors from 1 to 9. So every example may only name real parameters, and
numbers have to be placeholders such as ``<number>``.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

import pytest

from app_check import ROOT, load_handler_class, load_manifest
from core.agent.command_input import RECOGNIZED_COMMANDS, help_catalog
from core.agent.runner import _PROTOCOL_REPAIR_HINT_CONCRETE

APP_IDS = sorted(p.parent.name for p in (ROOT / "apps").glob("*/manifest.py"))
# These two describe their usage in prose instead of a JSON example.
_PROSE_ONLY = {"terminal", "workflow"}
_KEY_RE = re.compile(r'"((?:[^"\\]|\\.)*)"\s*(\([^)]*\))?\s*:')
_NUMBER_VALUE_RE = re.compile(r'"\s*:\s*-?\d')


def _examples(text: str) -> Iterator[str]:
    """Yield each outermost ``{...}`` span; braces inside strings are ignored.

    Examples are deliberately not strict JSON (``"a"|"b"``, ``<number>``), so
    ``json.loads`` cannot be used here.
    """
    depth, start, in_string, escaped = 0, 0, False, False
    for i, char in enumerate(text):
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == '"' and depth:
            in_string = not in_string
        elif not in_string and char == "{":
            start = i if depth == 0 else start
            depth += 1
        elif not in_string and char == "}" and depth:
            depth -= 1
            if depth == 0:
                yield text[start:i + 1]


def _top_level_keys(example: str) -> tuple[list[str], list[str]]:
    """Return ``(keys, aliases)``; aliases are the ``"key" (or "alias")`` names."""
    keys: list[str] = []
    aliases: list[str] = []
    depth, i = 0, 0
    while i < len(example):
        match = _KEY_RE.match(example, i) if depth == 1 else None
        if match:
            keys.append(match.group(1))
            aliases += re.findall(r'"([^"]+)"', match.group(2) or "")
            i = match.end()
        elif example[i] == '"':
            i = re.compile(r'"(?:[^"\\]|\\.)*"').match(example, i).end()
        else:
            depth += {"{": 1, "[": 1, "}": -1, "]": -1}.get(example[i], 0)
            i += 1
    return keys, aliases


def _unexecuted_examples(app_id: str) -> list[str]:
    handler_class = load_handler_class(app_id)
    try:
        handler = handler_class()
    except TypeError:
        handler = handler_class(context=None)
    return [e for e in _examples(handler.generate_interface({})) if _top_level_keys(e)[0]]


def test_extractor_finds_wrong_names_and_numbers() -> None:
    """Guard the checker itself, so the tests below cannot pass vacuously."""
    text = 'Run {"path" (or "file"): "...", "n": 5, "x_json": "{\\"y\\":1}"} or {"op":"a"|"b"}.'

    first, second = _examples(text)

    assert _top_level_keys(first) == (["path", "n", "x_json"], ["file"])
    assert _top_level_keys(second) == (["op"], [])
    assert _NUMBER_VALUE_RE.search(first)
    assert _NUMBER_VALUE_RE.search('{"x_json": "{\\"y\\":1}"}')
    assert not _NUMBER_VALUE_RE.search('{"n": <number>, "date": "2025-01-01"}')


@pytest.mark.parametrize("app_id", APP_IDS)
def test_usage_example_matches_the_schema(app_id: str) -> None:
    examples = _unexecuted_examples(app_id)
    assert bool(examples) != (app_id in _PROSE_ONLY), examples

    declared = {p["name"] for p in load_manifest(app_id).get("parameters", [])}
    source = (ROOT / "apps" / app_id / "handler.py").read_text(encoding="utf-8")
    for example in examples:
        keys, aliases = _top_level_keys(example)
        assert set(keys) <= declared, f"unknown parameter in {example}"
        # An advertised alias is not in the manifest, but the handler reads it.
        for alias in aliases:
            assert source.count(f'"{alias}"') > 1, f"alias {alias!r} is never read"
        assert not _NUMBER_VALUE_RE.search(example), f"literal number in {example}"


def test_core_command_examples_match_the_protocol() -> None:
    for name, entry in help_catalog().items():
        for example in _examples(entry["usage"]):
            keys, _ = _top_level_keys(example)
            if "command" in keys:
                command = re.search(r'"command": "([^"]+)"', example).group(1)
                # "batch" shows a list of other commands, never itself.
                assert command == name or name == "batch"
                assert command in RECOGNIZED_COMMANDS
            assert not _NUMBER_VALUE_RE.search(example), example

    # The repair hint nests one edit_file call; its arguments must be real too.
    outer = list(_examples(_PROTOCOL_REPAIR_HINT_CONCRETE.replace("{blob}", "")))[-1]
    params = next(_examples(outer.split('"params":', 1)[1]))
    declared = {p["name"] for p in load_manifest("edit_file")["parameters"]}
    assert set(_top_level_keys(params)[0]) <= declared
