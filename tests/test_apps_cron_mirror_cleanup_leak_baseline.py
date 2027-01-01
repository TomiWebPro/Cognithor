"""``cron_job`` re-arm removes a fired mirror alarm instead of leaking it (#328).

``cron_job`` mirrors each job's ``next_run`` into a core ``[cron:<id>]`` alarm.
``AlarmService.cancel_alarm`` only matches pending (``triggered = 0``) rows, so
once the scheduler fired a mirror, the re-arm could not delete it and every
rebuilt context kept announcing it. ``_drop_mirror_alarm`` now falls back to
``acknowledge_alarm``, which ``AppHandlerContext`` delegates. The file keeps
its original name.

Observation smokes, no DB or network: structural facts about the accessors,
plus the real drop helper driven with a recording context.
"""

from __future__ import annotations

import inspect

from app_check import ROOT  # puts ROOT on sys.path
from apps.cron_job import handler as cron
from core.app.app_manager import AppHandlerContext
from core.time.alarm_service import AlarmService, build_alarm_notification

AGENT = "agent-328"
CRON_ID = "cron-job-1"


class _Ctx:
    """Recording stand-in for AppHandlerContext's alarm API (no real DB)."""

    def __init__(self, rows: list[dict]) -> None:
        self.rows = [dict(r) for r in rows]
        self.cancel_calls: list[tuple[str, str]] = []

    def cancel_alarm(self, alarm_id: str, agent_id: str) -> bool:
        # Mirrors AlarmService.cancel_alarm: only a pending (triggered=0) row
        # matches, so an already-fired mirror is never deleted.
        self.cancel_calls.append((alarm_id, agent_id))
        row = next(
            (r for r in self.rows if r["id"] == alarm_id and not r.get("triggered")),
            None,
        )
        if row is None:
            return False
        self.rows.remove(row)
        return True

    def acknowledge_alarm(self, alarm_id: str, agent_id: str) -> bool:
        # Mirrors AlarmService.acknowledge_alarm: deletes by id, no triggered guard.
        row = next((r for r in self.rows if r["id"] == alarm_id), None)
        if row is None:
            return False
        self.rows.remove(row)
        return True


def test_drop_mirror_falls_back_to_acknowledge() -> None:
    """#328: cancel first; acknowledge only when nothing pending matched."""
    src = inspect.getsource(cron._drop_mirror_alarm)
    assert "if not ctx.cancel_alarm(str(alarm_id), agent_id):" in src
    assert "acknowledge_alarm" in src
    # The re-arm path drops the old mirror the same way.
    assert "_drop_mirror_alarm(ctx, agent_id, job)" in inspect.getsource(cron._check_jobs)


def test_cancel_is_triggered_gated_but_acknowledge_is_delegated() -> None:
    """#328: the accessor that can delete a fired row is reachable by apps."""
    assert "triggered = 0" in inspect.getsource(AlarmService.cancel_alarm)
    ack_src = inspect.getsource(AlarmService.acknowledge_alarm)
    assert "triggered = 0" not in ack_src
    assert "DELETE FROM agent_alarms WHERE id = ?" in ack_src
    assert callable(AppHandlerContext.acknowledge_alarm)


def test_triggered_fetch_is_unbounded() -> None:
    """KNOWN BASELINE (#328): every stranded row is re-read each rebuild."""
    src = inspect.getsource(AlarmService.get_triggered_alarms)
    assert "triggered = 1" in src
    assert "LIMIT" not in src


def test_fired_mirror_is_cleared_on_rearm() -> None:
    """#328: cancel misses the fired mirror and acknowledge removes it."""
    ctx = _Ctx([{"id": CRON_ID, "message": f"[cron:{CRON_ID}] job: tick", "triggered": 1}])
    job = {"id": "job-1", "alarm_id": CRON_ID}

    cron._drop_mirror_alarm(ctx, AGENT, job)

    assert ctx.cancel_calls == [(CRON_ID, AGENT)]
    assert ctx.rows == []


def test_phantom_id_renders_as_a_permanent_awaiting_reminder() -> None:
    """#328: why the cleanup matters: a left-over id is announced every turn."""
    banner = build_alarm_notification([], [CRON_ID])
    assert "[Alarm Ringing!]" not in banner
    assert "awaiting acknowledgement" in banner
    assert CRON_ID in banner
