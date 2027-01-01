"""Request echoes in four test-tooling apps are bounded (#470).

``test_coverage_map``, ``test_scaffold``, ``test_selector`` and
``patch_sketch`` put model-supplied request values into ``request_lines``.
``build_interface`` joins those lines with no width cap and state is tabs, not
a transcript (agent.md rule 1), so each app caps the displayed value itself.
The file keeps its original name.

One render per app with a long sentinel, READING lengths and longest lines —
never interface wording.
"""

from __future__ import annotations

from apps.patch_sketch.handler import generate_patch_sketch_interface
from apps.test_coverage_map.handler import generate_test_coverage_map_interface
from apps.test_scaffold.handler import generate_test_scaffold_interface
from apps.test_selector.handler import generate_test_selector_interface

LONG = "Z" * 20_000
SHORT = "z"


def _assert_capped(short: str, long_: str) -> None:
    """The value's start is shown, its bulk is not, and the tab barely grows."""
    assert "Z" * 100 in long_
    assert "Z" * 201 not in long_
    assert len(long_) < len(short) + 600
    assert max(len(line) for line in long_.splitlines()) <= 300


def test_test_coverage_map_source_paths_echo_is_capped() -> None:
    """#470: Sources:/Tests: show only the start of each request value."""
    short = generate_test_coverage_map_interface(
        {"source_paths": SHORT, "test_paths": SHORT}, tab_label="t"
    )
    long_ = generate_test_coverage_map_interface(
        {"source_paths": LONG, "test_paths": LONG}, tab_label="t"
    )
    _assert_capped(short, long_)


def test_test_scaffold_symbol_echo_is_capped() -> None:
    """#470: the Symbol: line is bounded."""
    short = generate_test_scaffold_interface({"symbol": SHORT}, tab_label="t")
    long_ = generate_test_scaffold_interface({"symbol": LONG}, tab_label="t")
    _assert_capped(short, long_)


def test_test_selector_working_dir_echo_is_capped() -> None:
    """#470: the Dir: line is bounded."""
    short = generate_test_selector_interface({"working_dir": SHORT}, tab_label="t")
    long_ = generate_test_selector_interface({"working_dir": LONG}, tab_label="t")
    _assert_capped(short, long_)


def test_patch_sketch_path_echo_is_capped_well_below_the_interface_cap() -> None:
    """#470: the Path: echo has its own cap, not just the 6,000-char one."""
    short = generate_patch_sketch_interface({"path": SHORT}, tab_label="t")
    long_ = generate_patch_sketch_interface({"path": LONG}, tab_label="t")
    _assert_capped(short, long_)
