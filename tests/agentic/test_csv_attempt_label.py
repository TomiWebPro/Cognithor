"""Unit tests for the results.csv arm label.

Repeat ids are reused across batches of the same probe, so the arm label is
the only batch separator in the CSV.  ``COGNITHOR_CSV_ATTEMPT`` tags new rows
as ``<arm>@<tag>``; superseded rows carry ``@superseded``.  See
``_csv_arm_label`` in ``run_agentic_eval.py``.
"""

from __future__ import annotations

import csv

import run_agentic_eval


def _rows(path):
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def test_arm_label_unchanged_without_attempt(monkeypatch):
    monkeypatch.delenv("COGNITHOR_CSV_ATTEMPT", raising=False)
    monkeypatch.setattr(run_agentic_eval, "ARM", "cognithor-e11a")
    assert run_agentic_eval._csv_arm_label() == "cognithor-e11a"


def test_arm_label_tagged_with_attempt(monkeypatch):
    monkeypatch.setenv("COGNITHOR_CSV_ATTEMPT", "e11a4")
    monkeypatch.setattr(run_agentic_eval, "ARM", "cognithor-e11a")
    assert run_agentic_eval._csv_arm_label() == "cognithor-e11a@e11a4"


def test_blank_attempt_is_ignored(monkeypatch):
    monkeypatch.setenv("COGNITHOR_CSV_ATTEMPT", "  ")
    monkeypatch.setattr(run_agentic_eval, "ARM", "cognithor-e11a")
    assert run_agentic_eval._csv_arm_label() == "cognithor-e11a"


def test_append_csv_writes_tagged_arm_and_keeps_schema(tmp_path, monkeypatch):
    monkeypatch.setenv("COGNITHOR_CSV_ATTEMPT", "batch2")
    monkeypatch.setattr(run_agentic_eval, "ARM", "cognithor-e11a")
    monkeypatch.setattr(run_agentic_eval, "TEMPERATURE", 0.0)
    csv_path = tmp_path / "results.csv"
    results = [{
        "id": "task-a",
        "goals": [
            {"index": 1, "ok": True, "status": "completed", "turn_count": 2,
             "elapsed_seconds": 3.0,
             "usage": {"input_tokens": 10, "output_tokens": 4, "cost": 0.0}},
            {"index": 2, "ok": False, "status": "max_turns", "turn_count": 5,
             "elapsed_seconds": 9.0,
             "usage": {"input_tokens": 20, "output_tokens": 8, "cost": 0.0}},
        ],
    }]
    run_agentic_eval._append_csv(csv_path, results, "opencode-go::m")

    rows = _rows(csv_path)
    assert [r["task"] for r in rows] == ["task-a#1", "task-a#2"]
    assert {r["arm"] for r in rows} == {"cognithor-e11a@batch2"}
    assert list(rows[0]) == run_agentic_eval.CSV_FIELDS  # 11-column schema kept
    # A later batch without the tag appends under the plain arm.
    monkeypatch.delenv("COGNITHOR_CSV_ATTEMPT")
    run_agentic_eval._append_csv(csv_path, results[:1], "opencode-go::m")
    assert _rows(csv_path)[-1]["arm"] == "cognithor-e11a"
