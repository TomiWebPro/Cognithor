"""Unit tests for the E6 wake-arm CSV rows and wake-detail parsing.

The wake outbox detail is the only durable home of a wake's turn count and
corrective-hint counters (no run row or event stream is kept), and a CSV row
must carry the model of the arm that produced it - the iceman D-arm rows were
once written as subq by a fallback label.
"""

from __future__ import annotations

import e6_wake_arm


def _wake(label, detail, status="completed", wake_s=9.5, usage=(4355, 427)):
    turns, hints = e6_wake_arm._parse_wake_detail(detail)
    return {
        "label": label,
        "alarm_row_left": [],
        "wake": {"status": status, "detail": detail,
                 "turns": turns, "hints": hints, "wake_s": wake_s},
        "wake_usage": {"input_tokens": usage[0], "output_tokens": usage[1]},
    }


def _arm(model, wakes):
    return {"arm": "D", "model": model, "wakes": wakes}


def test_parse_wake_detail_with_hints():
    turns, hints = e6_wake_arm._parse_wake_detail(
        'turns=2 hints={"protocol_repair":0,"repeat":0,"wrap_up":1}')
    assert turns == 2
    assert hints == {"protocol_repair": 0, "repeat": 0, "wrap_up": 1}


def test_parse_wake_detail_old_shape_and_reason_text():
    assert e6_wake_arm._parse_wake_detail("turns=3") == (3, {})
    assert e6_wake_arm._parse_wake_detail("agent paused") == (None, {})
    assert e6_wake_arm._parse_wake_detail(None) == (None, {})
    # A malformed hint payload must not lose the turn count.
    assert e6_wake_arm._parse_wake_detail("turns=4 hints={oops") == (4, {})


def test_rows_carry_the_arm_model_not_the_subq_default():
    arm = _arm("opencode-go::iceman-contributor-free", [
        _wake("D-fresh-2h", "turns=2"),
        _wake("D-grown-6h", 'turns=1 hints={"protocol_repair":0,"repeat":0,"wrap_up":0}'),
    ])
    records = e6_wake_arm._wake_records(arm)
    assert records["model"] == "opencode-go::iceman-contributor-free"
    assert records["model"] != e6_wake_arm.MODEL_REF
    assert [r["id"] for r in records["rows"]] == [
        "e6-wake-D-fresh-2h", "e6-wake-D-grown-6h"]
    assert [r["goals"][0]["turn_count"] for r in records["rows"]] == [2, 1]


def test_rows_keep_pass_criterion_and_tokens():
    arm = _arm("opencode-go::subq-savant-1.4-free", [
        _wake("A-fresh-2h", "turns=2"),
        {"label": "A-grown-6h", "alarm_row_left": [{"id": "alarm-1"}],
         "wake": {"status": "completed", "detail": "turns=1"},
         "wake_usage": {"input_tokens": 10, "output_tokens": 2}},
    ])
    rows = e6_wake_arm._wake_records(arm)["rows"]
    assert rows[0]["goals"][0]["ok"] is True
    assert rows[1]["goals"][0]["ok"] is False  # completed but the alarm still rings
    assert rows[0]["goals"][0]["usage"]["input_tokens"] == 4355


def test_hint_totals_sum_across_wakes():
    arm = _arm("opencode-go::beam-contributor", [
        _wake("D-fresh-2h", 'turns=3 hints={"protocol_repair":1,"repeat":0,"wrap_up":1}'),
        _wake("D-grown-6h", 'turns=2 hints={"protocol_repair":0,"repeat":2,"wrap_up":0}'),
    ])
    assert e6_wake_arm._wake_records(arm)["hint_totals"] == {
        "protocol_repair": 1, "wrap_up": 1, "repeat": 2}


def test_arm_without_a_model_yields_none_so_the_caller_skips_it():
    records = e6_wake_arm._wake_records(_arm(None, [_wake("D-fresh-2h", "turns=2")]))
    assert records["model"] is None
    assert len(records["rows"]) == 1
