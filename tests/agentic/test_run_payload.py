"""Unit tests for the per-goal run payload (``_run_payload``).

The evaluator's ``--max-turns`` flag exists so one arm can shorten a task's
turn budget (research: does the T-2 wrap-up hint change the tail?); without
the flag the task definition must win unchanged.
"""

from __future__ import annotations

import run_agentic_eval


def test_task_max_turns_wins_by_default(monkeypatch):
    monkeypatch.setattr(run_agentic_eval, "MAX_TURNS", None)
    payload = run_agentic_eval._run_payload(
        {"max_turns": 20, "timeout_seconds": 600}, "goal")
    assert payload["max_turns"] == 20
    assert payload["timeout_seconds"] == 600
    assert payload["max_tokens"] == 32768
    assert payload["goal"] == "goal"


def test_missing_max_turns_defaults_to_20(monkeypatch):
    monkeypatch.setattr(run_agentic_eval, "MAX_TURNS", None)
    assert run_agentic_eval._run_payload({}, "g")["max_turns"] == 20


def test_cli_override_wins_over_task(monkeypatch):
    monkeypatch.setattr(run_agentic_eval, "MAX_TURNS", 12)
    assert run_agentic_eval._run_payload({"max_turns": 20}, "g")["max_turns"] == 12


def test_arm_label_reaches_the_csv(tmp_path, monkeypatch):
    monkeypatch.setattr(run_agentic_eval, "ARM", "cognithor-mt12")
    monkeypatch.setattr(run_agentic_eval, "TEMPERATURE", 0.0)
    results = [{
        "id": "t",
        "goals": [{
            "index": 1, "ok": True, "status": "completed", "turn_count": 5,
            "elapsed_seconds": 1.0,
            "usage": {"input_tokens": 1, "output_tokens": 2, "cost": 0.0},
        }],
    }]
    csv_path = tmp_path / "results.csv"
    run_agentic_eval._append_csv(csv_path, results, "opencode-go::m")
    rows = csv_path.read_text(encoding="utf-8").splitlines()
    assert rows[0].startswith("model,task,arm,")
    assert rows[1].split(",")[2] == "cognithor-mt12"


def test_reply_contains_assertion():
    from pathlib import Path

    spec = {"type": "reply_contains", "text": "30"}
    ok, _ = run_agentic_eval._check_assertion(
        None, "agent", Path("."), spec,
        {"final_response": "policy refund-window-days 30"})
    assert ok
    ok, detail = run_agentic_eval._check_assertion(
        None, "agent", Path("."), spec,
        {"final_response": "I could not read the policy"})
    assert not ok and "30" in detail
