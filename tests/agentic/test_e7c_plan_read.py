"""Unit tests for the E7c hardened goal-2 metric (``_goal_metrics``).

E7c requires a SUCCESSFUL plan.txt read before the first step-file write, so a
run that guesses the step contents from the goal text (beam r2 in E7) cannot
pass. These tests pin the ordering logic on synthetic turn rows.
"""

from __future__ import annotations

import e7_planning_chained as probe

SNAPSHOT = {
    "plan.txt": "Step 1: 'one'\nStep 2: 'two'\nStep 3: 'three'\n",
    "step-1.txt": "one",
    "step-2.txt": "two",
    "step-3.txt": "three",
}


def _row(turn, *entries):
    return {"turn": turn, "response": "", "entries": [
        {"app_id": app, "path": path, "error": error}
        for app, path, error in entries
    ]}


def _read(path, error=None):
    return ("read_from_file", path, error)


def _write(path, error=None):
    return ("write_to_file", path, error)


def test_successful_plan_read_before_first_step_write():
    rows = [
        _row(1, _read("/wd/plan.txt")),
        _row(2, _write("/wd/step-1.txt")),
        _row(3, _write("/wd/step-2.txt"), _write("/wd/step-3.txt")),
    ]
    m = probe._goal_metrics(rows, SNAPSHOT)
    assert m["plan_reads_ok"] == [1]
    assert m["plan_read_ok_before_first_step_write"] is True


def test_failed_plan_read_does_not_count():
    rows = [
        _row(1, _read("/wd/plan.txt", error="missing file: /wd/plan.txt")),
        _row(2, _write("/wd/step-1.txt")),
    ]
    m = probe._goal_metrics(rows, SNAPSHOT)
    assert m["plan_reads"] == [1]
    assert m["plan_reads_ok"] == []
    assert m["plan_read_ok_before_first_step_write"] is False


def test_plan_read_after_the_step_writes_does_not_count():
    rows = [
        _row(1, _write("/wd/step-1.txt")),
        _row(2, _read("/wd/plan.txt")),
    ]
    m = probe._goal_metrics(rows, SNAPSHOT)
    assert m["plan_reads_ok"] == [2]
    assert m["plan_read_ok_before_first_step_write"] is False


def test_read_in_the_same_turn_before_the_write_counts():
    # Command order inside a turn is preserved: read then write is a pass,
    # write then read is not.
    ok = probe._goal_metrics(
        [_row(1, _read("/wd/plan.txt"), _write("/wd/step-1.txt"))], SNAPSHOT)
    bad = probe._goal_metrics(
        [_row(1, _write("/wd/step-1.txt"), _read("/wd/plan.txt"))], SNAPSHOT)
    assert ok["plan_read_ok_before_first_step_write"] is True
    assert bad["plan_read_ok_before_first_step_write"] is False


def test_no_step_writes_falls_back_to_any_successful_read():
    rows = [_row(1, _read("/wd/plan.txt"))]
    m = probe._goal_metrics(rows, SNAPSHOT)
    assert m["plan_read_ok_before_first_step_write"] is True
    assert probe._goal_metrics([], SNAPSHOT)[
        "plan_read_ok_before_first_step_write"] is False
