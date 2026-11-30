"""Uncapped model request echoes in four test-tooling apps (#470).

``test_coverage_map``, ``test_scaffold``, ``test_selector`` and
``patch_sketch`` append model-supplied request values straight to
``request_lines``. ``build_interface`` joins those lines with no width cap, so
one oversized value is re-sent on every context rebuild (agent.md rule 1:
state is tabs, not a transcript). The first three apply no final render cap at
all; ``patch_sketch`` caps the whole interface at 6,000 chars — still ~1.5k
tokens of echoed request, far above the ~200-char ``truncate_text`` guard its
siblings use for result fields.

Observation smokes: structural facts (raw echo site, no truncate_text, final
cap constants) plus one functional render per app with a >200-char sentinel
value, READING render lengths and longest lines — never interface wording.
Pinned as a KNOWN BASELINE so app-local truncate_text + truncate_lines caps
flip these. No app, core or shared-lib edits.
"""

from __future__ import annotations

from pathlib import Path

from app_check import ROOT

from apps.patch_sketch.handler import generate_patch_sketch_interface
from apps.test_coverage_map.handler import generate_test_coverage_map_interface
from apps.test_scaffold.handler import generate_test_scaffold_interface
from apps.test_selector.handler import generate_test_selector_interface

LONG = "Z" * 20_000
SHORT = "z"


def _source(app_id: str) -> str:
    return (Path(ROOT) / "apps" / app_id / "handler.py").read_text(encoding="utf-8")


def _no_echo_cap(src: str) -> None:
    """Pin that no request-line echo runs through truncate_text."""
    echo_lines = [ln for ln in src.splitlines() if "request_lines.append" in ln]
    assert echo_lines
    assert not any("truncate_text" in ln for ln in echo_lines)


def test_test_coverage_map_source_paths_echo_render_uncapped_known_baseline() -> None:
    """KNOWN BASELINE (#470): Sources:/Tests: carry the whole request values."""
    src = _source("test_coverage_map")
    assert 'request_lines.append(f"  Sources: {params[\'source_paths\']}")' in src
    assert 'request_lines.append(f"  Tests: {params[\'test_paths\']}")' in src
    _no_echo_cap(src)

    short = generate_test_coverage_map_interface({"source_paths": SHORT}, tab_label="t")
    long_ = generate_test_coverage_map_interface(
        {"source_paths": LONG, "test_paths": LONG}, tab_label="t"
    )
    assert LONG in long_
    assert len(long_) > len(short) + 30_000


def test_test_scaffold_symbol_echo_render_uncapped_known_baseline() -> None:
    """KNOWN BASELINE (#470): the Symbol: line carries the whole value."""
    src = _source("test_scaffold")
    assert 'request_lines.append(f"  Symbol: {params.get(\'symbol\')}")' in src
    _no_echo_cap(src)

    short = generate_test_scaffold_interface({"symbol": SHORT}, tab_label="t")
    long_ = generate_test_scaffold_interface({"symbol": LONG}, tab_label="t")
    assert LONG in long_
    assert len(long_) > len(short) + 19_000


def test_test_selector_working_dir_echo_render_uncapped_known_baseline() -> None:
    """KNOWN BASELINE (#470): the Dir: line carries the whole working_dir."""
    src = _source("test_selector")
    assert 'request_lines.append(f"  Dir: {params[\'working_dir\']}")' in src
    _no_echo_cap(src)

    short = generate_test_selector_interface({"working_dir": SHORT}, tab_label="t")
    long_ = generate_test_selector_interface({"working_dir": LONG}, tab_label="t")
    assert LONG in long_
    assert len(long_) > len(short) + 19_000


def test_patch_sketch_path_echo_final_cap_is_6000_not_200_known_baseline() -> None:
    """KNOWN BASELINE (#470): the Path: echo is raw and only the whole-
    interface 6,000-char cap bounds it — ~1.5k tokens every rebuild.
    """
    src = _source("patch_sketch")
    assert (
        'request_lines.append(f"  Path: {params.get(\'path\') or (result or {}).get(\'path\')}")'
        in src
    )
    _no_echo_cap(src)
    assert "_INTERFACE_MAX_CHARS = 6_000" in src
    assert "max_chars=_INTERFACE_MAX_CHARS" in src

    short = generate_patch_sketch_interface({"path": SHORT}, tab_label="t")
    long_ = generate_patch_sketch_interface({"path": LONG}, tab_label="t")
    assert "Z" * 5_000 in long_  # ~6k chars of raw echo survive the final cap
    assert len(long_) > len(short) + 5_000
    assert max(len(line) for line in long_.splitlines()) > 5_000
