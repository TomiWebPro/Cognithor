"""Ten apps must bound the model-supplied request fields they echo (#473).

``build_interface`` (``apps/_lib/interface.py``) extends the tab lines with
``request_lines`` verbatim, and state is tabs, not a transcript, so one
oversized value would be paid again on every context rebuild. These apps used
to echo such values raw; each now caps the displayed value. The file keeps its
original name.

Companion to #470 with a disjoint app set.
"""

from __future__ import annotations

import pytest

from apps.code_grep.handler import generate_code_grep_interface
from apps.code_outline.handler import generate_code_outline_interface
from apps.edit_plan.handler import generate_edit_plan_interface
from apps.file_watch.handler import generate_file_watch_interface
from apps.git.handler import generate_git_interface
from apps.image_describe.handler import generate_image_describe_interface
from apps.read_from_file.handler import generate_read_file_interface
from apps.sqlite_query.handler import generate_sqlite_query_interface
from apps.text_diff.handler import generate_text_diff_interface
from apps.write_to_file.handler import generate_write_file_interface

LONG = "Z" * 20_000
SHORT = "z"

# Longest tab line allowed once a value is capped (200 chars plus label/suffix).
MAX_LINE = 300

# app -> (request key, renderer)
ECHOES = {
    "code_grep": ("query", generate_code_grep_interface),
    "git": ("working_dir", generate_git_interface),
    "text_diff": ("a_path", generate_text_diff_interface),
    "code_outline": ("path", generate_code_outline_interface),
    "edit_plan": ("target", generate_edit_plan_interface),
    "write_to_file": ("filePath", generate_write_file_interface),
    "read_from_file": ("filePath", generate_read_file_interface),
    "file_watch": ("path", generate_file_watch_interface),
    "sqlite_query": ("dbPath", generate_sqlite_query_interface),
    "image_describe": ("filePath", generate_image_describe_interface),
}


@pytest.mark.parametrize("app_id", sorted(ECHOES))
def test_long_request_value_renders_capped(app_id: str) -> None:
    """#473: a 20k value is cut to a bounded line, but its start stays visible."""
    key, renderer = ECHOES[app_id]
    long_ = renderer({key: LONG}, tab_label="t")

    assert "Z" * 100 in long_, f"{app_id}: request value no longer echoed"
    assert "Z" * 201 not in long_, f"{app_id}: echo is not capped"
    echo_lines = [ln for ln in long_.splitlines() if "Z" * 100 in ln]
    assert max(len(ln) for ln in echo_lines) <= MAX_LINE


def test_sqlite_query_caps_both_query_and_database_path() -> None:
    """#473: neither the query preview nor the Database: line is unbounded."""
    out = generate_sqlite_query_interface(
        {"dbPath": LONG, "query": "Y" * 20_000}, tab_label="t"
    )
    assert "Z" * 100 in out and "Y" * 100 in out
    assert "Z" * 201 not in out and "Y" * 201 not in out


def test_short_request_values_stay_compact_control() -> None:
    """Control (#473): short values produce small tabs with no truncation."""
    for app_id, (key, renderer) in ECHOES.items():
        out = renderer({key: SHORT}, tab_label="t")
        assert len(out) < 800, f"{app_id}: short render grew unexpectedly"
        assert "truncated" not in out.lower()
