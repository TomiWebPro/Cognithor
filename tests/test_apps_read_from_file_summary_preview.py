"""read_from_file's past-action summary carries a bounded preview of the text read.

Q17 probe 2026-12-21: when the context budget binds, the just-read tab body is
compacted before the next turn and the past-action row (the other channel the
result reaches the model through) kept only "Read <path> (size, lines,
offset ...)" - the file content was in 0 context samples although it had been
read 5-6 times, and the agent re-read it in a loop. The summary now appends a
whitespace-collapsed, budget-bounded preview, mirroring list_directory's
entry-name preview (9fe4b23). compact_for_past_action truncates the summary at
300 chars, so the whole line stays under that.
"""

from __future__ import annotations

from apps.read_from_file.handler import execute_read_file


def _config(tmp_path):
    return {"fs_allow_roots": [str(tmp_path)]}


def test_preview_is_in_the_summary(tmp_path) -> None:
    path = tmp_path / "notes.md"
    path.write_text("meeting notes\nFACT-1: zephyr\nalice owns the deploy\n", encoding="utf-8")
    result = execute_read_file(str(path), app_config=_config(tmp_path))
    summary = result["past_action_summary"]
    assert result["success"] is True
    assert summary.startswith(f"Read {result['path']} (")
    assert "FACT-1: zephyr" in summary
    assert "alice owns the deploy" in summary


def test_summary_stays_under_the_compact_cap(tmp_path) -> None:
    path = tmp_path / ("deep-" + "d" * 60) / "f.txt"
    path.parent.mkdir(parents=True)
    path.write_text("x " * 5000, encoding="utf-8")
    summary = execute_read_file(str(path), app_config=_config(tmp_path))["past_action_summary"]
    # compact_for_past_action truncates kept fields at 1000; keep headroom for its marker.
    assert len(summary) <= 1000
    assert summary.endswith("...")


def test_preview_is_single_line(tmp_path) -> None:
    path = tmp_path / "multi.txt"
    path.write_text("line one\n\tline two\n\nline three", encoding="utf-8")
    summary = execute_read_file(str(path), app_config=_config(tmp_path))["past_action_summary"]
    assert "\n" not in summary
    assert "line one line two line three" in summary


def test_empty_file_has_no_preview(tmp_path) -> None:
    path = tmp_path / "empty.txt"
    path.write_text("", encoding="utf-8")
    summary = execute_read_file(str(path), app_config=_config(tmp_path))["past_action_summary"]
    assert summary.startswith("Read ")
    assert not summary.endswith(":")


def test_truncated_window_keeps_the_suffix_and_preview(tmp_path) -> None:
    path = tmp_path / "big.txt"
    path.write_text("FACT-1: zephyr\n" + "y" * 300, encoding="utf-8")
    result = execute_read_file(str(path), app_config=_config(tmp_path), max_chars=20)
    summary = result["past_action_summary"]
    assert result["truncated"] is True
    assert ", truncated)" in summary
    assert "FACT-1: zephyr" in summary
