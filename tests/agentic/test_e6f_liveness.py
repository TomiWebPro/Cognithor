"""Unit tests for the E6f real-clock lifespan probe's pure helpers.

The probe idles for real hours, so the parts that decide what counts as a
pass, a liveness gap or a clock drift must be right before the long run:
- a wake passes only when it completed AND acknowledged its alarm;
- a server restart is not a thread gap (the sample after a new PID starts a
  fresh continuity window), but a missing scheduler thread on the same PID is;
- drift is agent-clock minus real-clock, computed from /time/config.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

import e6f_real_clock_lifespan as P

NOW = datetime(2026, 12, 20, 4, 0, 0, tzinfo=timezone.utc)


def _cfg(ratio=1.0, real_offset=0.0, agent_offset=0.0):
    return {
        "real_epoch": (NOW - timedelta(seconds=real_offset)).isoformat(),
        "agent_epoch": (NOW - timedelta(seconds=agent_offset)).isoformat(),
        "ratio": ratio,
    }


def test_parse_alarm_minutes_sorts_and_rejects():
    assert P._parse_alarm_minutes("110,60") == [60.0, 110.0]
    assert P._parse_alarm_minutes(" 5 ") == [5.0]
    for bad in ("", "0", "-3", "x"):
        with pytest.raises(ValueError):
            P._parse_alarm_minutes(bad)


def test_drift_is_zero_at_ratio_one_and_scales_with_ratio():
    # Same epochs: agent time == real time at ratio 1.
    assert P._drift_seconds(_cfg(1.0), NOW) == 0.0
    # Agent epoch 100 s later than the real epoch at ratio 1 -> +100 s drift.
    assert P._drift_seconds(_cfg(1.0, real_offset=0, agent_offset=-100), NOW) == 100.0
    # At ratio 2 the elapsed 0 s is doubled: still 0 now, but a past epoch splits.
    cfg = _cfg(2.0, real_offset=1000, agent_offset=1000)
    # agent_now = NOW + (NOW - real_epoch) * 2 ... real_epoch is 1000 s back,
    # so agent_now = NOW + 1000 s while real_now = NOW -> +1000 s drift.
    assert P._drift_seconds(cfg, NOW) == 1000.0


def test_drift_none_on_malformed_config():
    assert P._drift_seconds({}, NOW) is None
    assert P._drift_seconds({"real_epoch": "nope"}, NOW) is None


def test_wake_ok_requires_completed_and_acked():
    assert P._wake_ok({"status": "completed"}, []) is True
    # Completed but the alarm row is still there: not a pass.
    assert P._wake_ok({"status": "completed"}, [{"id": "a1"}]) is False
    assert P._wake_ok({"status": "empty_response"}, []) is False
    assert P._wake_ok({"status": "pending"}, []) is False


def _sample(elapsed, pid, names):
    return {"elapsed_min": elapsed,
            "server": {"pid": pid, "thread_names": names}}


def test_thread_gaps_flags_missing_thread_on_same_pid_only():
    both = ["alarm-scheduler", "alarm-wake-work", "python3"]
    samples = [
        _sample(0, 100, both),
        _sample(10, 100, ["alarm-scheduler", "python3"]),   # gap
        _sample(20, 100, both),
        _sample(30, 200, ["python3"]),                       # restart: no claim
        _sample(40, 200, ["alarm-scheduler", "python3"]),    # gap
    ]
    gaps = P._thread_gaps(samples)
    assert [g["elapsed_min"] for g in gaps] == [10, 40]
    assert gaps[0]["missing"] == ["alarm-wake-work"]
    assert gaps[1]["missing"] == ["alarm-wake-work"]
