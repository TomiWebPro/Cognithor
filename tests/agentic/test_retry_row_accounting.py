"""Unit tests for retry-row accounting in results.csv.

A read goal that is retried keeps only its last try in the report, so the
superseded tries' turns and tokens used to vanish from results.csv (E4h4:
68 CSV turns vs 110 raw turns across 15 tries).  ``_retry_rows`` turns every
superseded try into its own row tagged ``try<n>``; ``_append_csv`` renders the
tag as ``<task>#<index>@try<n>``.  The final try stays the untagged outcome
row, so filtering the tag reproduces the old numbers.
"""

from __future__ import annotations

import csv

import run_agentic_eval
import e4h_multi_tab_read_memory as H


def _goal(index, turns, ok=False, tag=None):
    goal = {"index": index, "ok": ok, "status": "stalled", "turn_count": turns,
            "elapsed_seconds": 1.0,
            "usage": {"input_tokens": 100, "output_tokens": 10, "cost": 0.0}}
    if tag:
        goal["csv_tag"] = tag
    return goal


def _rows(path):
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def test_tagged_goal_keeps_index_and_tag(tmp_path, monkeypatch):
    monkeypatch.setattr(run_agentic_eval, "ARM", "cognithor-e4h4-combined")
    monkeypatch.setattr(run_agentic_eval, "TEMPERATURE", 0.0)
    csv_path = tmp_path / "results.csv"
    results = [{
        "id": "e4h4-a1",
        "goals": [_goal(1, 5, tag="try1"), _goal(1, 6, ok=True), _goal(3, 4)],
    }]
    run_agentic_eval._append_csv(csv_path, results, "opencode-go::m")

    rows = _rows(csv_path)
    assert [r["task"] for r in rows] == [
        "e4h4-a1#1@try1", "e4h4-a1#1", "e4h4-a1#3"]
    assert list(rows[0]) == run_agentic_eval.CSV_FIELDS  # 11-column schema kept
    assert {r["arm"] for r in rows} == {"cognithor-e4h4-combined"}


def test_single_goal_task_stays_untagged(tmp_path):
    csv_path = tmp_path / "results.csv"
    run_agentic_eval._append_csv(
        csv_path, [{"id": "swe-fix-calc", "goals": [_goal(1, 2, ok=True)]}],
        "opencode-go::m")
    assert _rows(csv_path)[0]["task"] == "swe-fix-calc"


def test_retry_rows_tag_every_superseded_try_only():
    tries = [
        {"try": 1, "res": _goal(1, 5)},
        {"try": 2, "res": _goal(1, 7, ok=True)},
    ]
    rows = H._retry_rows(tries)
    assert [r["csv_tag"] for r in rows] == ["try1"]
    assert rows[0]["turn_count"] == 5
    # The final try is the outcome row - never duplicated as a retry.
    assert all(r.get("csv_tag") != "try2" for r in rows)
    # Single-try goals have nothing superseded.
    assert H._retry_rows(tries[1:]) == []
    # The input goal dicts are not mutated.
    assert "csv_tag" not in tries[0]["res"]


def test_retry_rows_restore_the_raw_turn_total():
    # E4h4 shape: two read tries + one memory goal.  The old CSV kept only the
    # last try (6 + 4 = 10 turns); every try is 5 + 6 + 4 = 15.
    tries = [
        {"try": 1, "res": _goal(1, 5)},
        {"try": 2, "res": _goal(1, 6, ok=True)},
    ]
    memory = _goal(3, 4, ok=True)
    csv_rows = H._retry_rows(tries) + [tries[-1]["res"], memory]
    assert sum(r["turn_count"] for r in csv_rows) == 15
    assert sum(r["turn_count"] for r in [tries[-1]["res"], memory]) == 10
