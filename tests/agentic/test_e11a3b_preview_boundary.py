"""E11a3b: preview-boundary metrics of the E11a3 recall-loss probe.

The probe logic lives in e11a3_recall_loss.py; these tests pin the pure
helpers that make the E11a3b arm interpretable: the padded seed keeps the
target last in listing order, and the summary parser reads back exactly what
the 8-name past-action preview rendered.
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import e11a3_recall_loss as E11a3  # noqa: E402


def _summary_row(entries: int, names: list[str], omitted: int) -> str:
    preview = ", ".join(names)
    if omitted:
        preview += f", +{omitted} more"
    return (f'  [2026-12-19 10:00:00] HARNESS [list_directory]: '
            f'{{"success": true, "path": "/tmp/w", "returned_count": '
            f'{entries}, "truncated": false, "past_action_summary": '
            f'"Listed /tmp/w: {entries} entries (0 dirs, {entries} files), '
            f'returned {entries}: {preview}"}}')


def test_seed_for_two_is_the_historical_e11a3_seed():
    assert E11a3._seed_for(2) == {E11a3.EPHEMERAL: "oldest file\n",
                                 "keep.txt": "keep\n"}


def test_seed_for_ten_has_ten_files_and_keeps_the_target():
    seed = E11a3._seed_for(10)
    assert len(seed) == 10
    assert E11a3.EPHEMERAL in seed
    assert all(name.startswith("keep-") for name in seed
               if name != E11a3.EPHEMERAL)


def test_target_sorts_last_at_ten_files():
    # apps/list_directory sorts by (not is_dir, name.lower()); keepers start
    # with "k", the target with "z", so the target is the 10th name.
    assert E11a3._target_rank(2) == 2
    assert E11a3._target_rank(10) == 10


def test_summary_parser_reads_the_eight_name_preview():
    names = [f"keep-{i:02d}.txt" for i in range(1, 9)]
    parsed = E11a3._first_listing_summary(_summary_row(10, names, 2))
    assert parsed["entries"] == 10
    assert parsed["returned"] == 10
    assert parsed["names"] == names
    assert parsed["omitted"] == 2
    assert E11a3.TOKEN not in " ".join(parsed["names"])


def test_summary_parser_keeps_the_target_when_it_fits():
    parsed = E11a3._first_listing_summary(
        _summary_row(2, ["keep.txt", E11a3.EPHEMERAL], 0))
    assert parsed["names"] == ["keep.txt", E11a3.EPHEMERAL]
    assert parsed["omitted"] == 0
    assert E11a3.TOKEN in " ".join(parsed["names"])


def test_summary_parser_ignores_rows_without_a_listing():
    assert E11a3._first_listing_summary("no listing here") == {}
