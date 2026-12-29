"""list_directory's past-action summary carries the entry names it listed.

Probe 2026-12-16 (three kept subq runs steered into identical successful
listings): the full execute result had the entry names 12/12 times, but the
compacted past-action row the model sees kept only counts - 0/12. A model
without an open tab therefore repeated the same successful call until the
exact-repeat guard stalled it. The summary now previews a bounded slice of
the names so a non-tab execute still gives the model something to act on.
"""

from __future__ import annotations

from apps.list_directory.handler import execute_list_directory


def _config(tmp_path):
    # The system temp dir is never an implicit allowed root (issue #449).
    return {"fs_allow_roots": [str(tmp_path)]}


def _mkdir_with(tmp_path, names):
    for name in names:
        (tmp_path / name).write_text("x", encoding="utf-8")
    return str(tmp_path)


def test_names_are_in_the_summary(tmp_path) -> None:
    path = _mkdir_with(tmp_path, ["meeting-2026-12-08.md", "meeting-2026-12-10.md"])
    result = execute_list_directory(path, app_config=_config(tmp_path))
    summary = result["past_action_summary"]
    assert result["success"] is True
    assert "meeting-2026-12-08.md" in summary
    assert "meeting-2026-12-10.md" in summary
    assert "2 entries (0 dirs, 2 files)" in summary


def test_empty_directory_summary_has_no_preview(tmp_path) -> None:
    result = execute_list_directory(str(tmp_path), app_config=_config(tmp_path))
    summary = result["past_action_summary"]
    assert result["success"] is True
    assert "0 entries (0 dirs, 0 files)" in summary
    assert not summary.endswith(":")


def test_sixty_file_listing_keeps_every_name(tmp_path) -> None:
    # P1b: the preview is a high ceiling - a 60-file directory is ordinary.
    names = [f"file-{i:02d}.txt" for i in range(60)]
    path = _mkdir_with(tmp_path, names)
    summary = execute_list_directory(path, app_config=_config(tmp_path))["past_action_summary"]
    for name in names:
        assert name in summary
    assert " more" not in summary


def test_ten_file_listing_keeps_every_name(tmp_path) -> None:
    """E11a3b: an ordinary 10-file directory must not lose its 10th name."""
    names = [f"keep-{i:02d}.txt" for i in range(1, 10)] + ["zubrowka-7741.tmp"]
    path = _mkdir_with(tmp_path, names)
    summary = execute_list_directory(path, app_config=_config(tmp_path))["past_action_summary"]
    for name in names:
        assert name in summary
    assert " more" not in summary


def test_outrageous_listing_stays_bounded(tmp_path) -> None:
    # The listing itself is the ceiling: MAX_LIMIT=5000 entries of <=40-char
    # names, so the summary is bounded by the app's own slice, not a count cap.
    path = _mkdir_with(tmp_path, [f"{'n' * 36}-{i:04d}.txt" for i in range(5100)])
    result = execute_list_directory(path, app_config=_config(tmp_path))
    summary = result["past_action_summary"]
    assert result["returned_count"] == 5000
    assert "+100 more" in summary and summary.endswith(" (truncated)")


def test_long_names_are_capped(tmp_path) -> None:
    long_name = "a" * 80 + ".md"
    path = _mkdir_with(tmp_path, [long_name])
    summary = execute_list_directory(path, app_config=_config(tmp_path))["past_action_summary"]
    assert "a" * 80 not in summary
    assert "..." in summary


def test_truncated_listing_keeps_the_suffix_and_preview(tmp_path) -> None:
    path = _mkdir_with(tmp_path, [f"f{i}.txt" for i in range(5)])
    result = execute_list_directory(path, limit=2, app_config=_config(tmp_path))
    summary = result["past_action_summary"]
    assert result["truncated"] is True
    assert summary.endswith(" (truncated)")
    assert "f0.txt" in summary and "f1.txt" in summary
    assert "+3 more" in summary
