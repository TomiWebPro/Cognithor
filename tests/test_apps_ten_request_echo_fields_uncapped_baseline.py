"""Ten apps re-render uncapped model-supplied request fields every turn (#473).

``build_interface`` (``apps/_lib/interface.py``) extends the tab lines with
``request_lines`` verbatim. Ten apps append a model-supplied value to those
lines without ``truncate_text``, so a single oversized value is paid again on
every context rebuild (agent.md: state is tabs, not a transcript). ``git`` also
echoes ``working_dir`` a second time in its success lines; ``file_watch``
renders its path directly into ``lines``; ``sqlite_query`` bounds ``query`` at
200 chars but leaves the rendered ``Database:`` path unbounded; and
``image_describe`` counts only total characters, so one ~9.9k-char line
survives its 10k cap without a per-line bound.

This is the companion to #470 with a disjoint app set: #274, #295, #308,
#321, #390, #416 and #470 name none of these ten fields.

Observation smokes (agent.md rule 1: observe, don't assert wording): read each
echo site to pin that no render cap is applied, then drive the real renderer
with a >200-char sentinel and READ the rendered length and the longest line.
Pinned as a KNOWN BASELINE so app-local ``truncate_text`` / per-line caps flip
these. No app, core or shared-lib edits.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app_check import ROOT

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

# app -> (echo-site needle in handler.py, request key, renderer, min longest line)
ECHOES = {
    "code_grep": (
        "Query: {query}",
        "query",
        generate_code_grep_interface,
        19_000,
    ),
    "git": ("Working dir: {wd}", "working_dir", generate_git_interface, 19_000),
    "text_diff": (
        "{key}: {params[key]}",
        "a_path",
        generate_text_diff_interface,
        19_000,
    ),
    "code_outline": (
        "Path: {path}",
        "path",
        generate_code_outline_interface,
        19_000,
    ),
    "edit_plan": (
        "Target: {target}",
        "target",
        generate_edit_plan_interface,
        19_000,
    ),
    "write_to_file": (
        "Target file: {file_path}",
        "filePath",
        generate_write_file_interface,
        19_000,
    ),
    "read_from_file": (
        "Requested file: {file_path}",
        "filePath",
        generate_read_file_interface,
        19_000,
    ),
    "file_watch": (
        "Requested path: {path}",
        "path",
        generate_file_watch_interface,
        19_000,
    ),
    "sqlite_query": (
        "Database: {os.path.abspath(os.path.expanduser(db_path))}",
        "dbPath",
        generate_sqlite_query_interface,
        19_000,
    ),
    "image_describe": (
        "Requested file: {requested}",
        "filePath",
        generate_image_describe_interface,
        9_000,  # only the whole-interface 10k char cap engages
    ),
}


def _source(app_id: str) -> str:
    return (Path(ROOT) / "apps" / app_id / "handler.py").read_text(encoding="utf-8")


def test_all_ten_request_echo_sites_are_raw_known_baseline() -> None:
    """KNOWN BASELINE (#473): none of the ten echo sites truncates its value."""
    for app_id, (needle, _key, _renderer, _min) in ECHOES.items():
        lines = [ln for ln in _source(app_id).splitlines() if needle in ln]
        assert len(lines) == 1, f"{app_id}: expected one echo site"
        assert "truncate_text" not in lines[0], f"{app_id}: echo is capped"


@pytest.mark.parametrize("app_id", sorted(ECHOES))
def test_long_request_value_renders_uncapped_known_baseline(app_id: str) -> None:
    """KNOWN BASELINE (#473): a 20k value survives into the rebuilt tab."""
    _needle, key, renderer, min_line = ECHOES[app_id]
    short = renderer({key: SHORT}, tab_label="t")
    long_ = renderer({key: LONG}, tab_label="t")

    assert "Z" * 9_000 in long_, f"{app_id}: raw request value not echoed"
    assert max(len(ln) for ln in long_.splitlines()) > min_line
    assert len(long_) > len(short) + 8_000
    assert "Z" * 9_000 not in short


def test_sqlite_query_caps_query_but_not_the_database_path_known_baseline() -> None:
    """KNOWN BASELINE (#473): 200-char query guard, no Database: guard."""
    src = _source("sqlite_query")
    assert 'query[:200] + "..."' in src
    db_line = [ln for ln in src.splitlines() if "Database:" in ln]
    assert len(db_line) == 1
    assert "[:200]" not in db_line[0]
    assert "truncate_text" not in db_line[0]


def test_short_request_values_stay_compact_control() -> None:
    """Control (#473): short values produce small tabs with no truncation."""
    for app_id, (_needle, key, renderer, _min) in ECHOES.items():
        out = renderer({key: SHORT}, tab_label="t")
        assert len(out) < 800, f"{app_id}: short render grew unexpectedly"
        assert "truncated" not in out.lower()
