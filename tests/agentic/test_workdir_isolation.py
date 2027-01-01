"""Unit tests for per-run probe workdir isolation (``fresh_workdir``).

A probe that reuses one workdir across runs lets a stale artifact from an
earlier run fake a later run's assertion pass - E3b2's subq control "passed"
on a leftover ``out.txt``. Every run must get its own freshly seeded directory.
"""

from __future__ import annotations

import floor_probe


def _task():
    return {
        "id": "probe-test",
        "workdir": "agentic-eval/probe-test",
        "seed": {"input.txt": "SECRET\n"},
    }


def test_each_run_gets_its_own_seeded_workdir(tmp_path, monkeypatch):
    monkeypatch.setattr(floor_probe, "REPO", tmp_path)
    task = _task()
    first = floor_probe.fresh_workdir(task, "beam-r1")
    second = floor_probe.fresh_workdir(task, "beam-r2")
    assert first != second
    assert (first / "input.txt").read_text() == "SECRET\n"
    assert (second / "input.txt").read_text() == "SECRET\n"


def test_stale_artifact_does_not_leak_into_the_next_run(tmp_path, monkeypatch):
    monkeypatch.setattr(floor_probe, "REPO", tmp_path)
    task = _task()
    first = floor_probe.fresh_workdir(task, "beam-r1")
    (first / "out.txt").write_text("SECRET\n")  # artifact of the previous run
    second = floor_probe.fresh_workdir(task, "beam-r2")
    assert not (second / "out.txt").exists()


def test_reused_tag_is_wiped_and_reseeded(tmp_path, monkeypatch):
    monkeypatch.setattr(floor_probe, "REPO", tmp_path)
    task = _task()
    first = floor_probe.fresh_workdir(task, "beam-r1")
    (first / "out.txt").write_text("stale\n")
    again = floor_probe.fresh_workdir(task, "beam-r1")
    assert again == first
    assert not (again / "out.txt").exists()
    assert (again / "input.txt").read_text() == "SECRET\n"
