"""``cron_job`` re-arm cannot delete a fired mirror alarm, leaking phantom rows (#328).

``cron_job`` mirrors each job's ``next_run`` into a core ``[cron:<id>]`` alarm
so it shows in ``__time__`` and can wake an idle agent (done #133). When the 1 s
``AlarmScheduler`` flips that row to ``triggered = 1``, the next ``cron_job
check`` re-arm calls ``_drop_mirror_alarm`` (``apps/cron_job/handler.py:94-97``)::

    def _drop_mirror_alarm(ctx, agent_id, job):
        alarm_id = job.get("alarm_id")
        if alarm_id:
            ctx.cancel_alarm(str(alarm_id), agent_id)   # return value ignored

But ``AlarmService.cancel_alarm`` (``core/time/alarm_service.py:352-375``)
gates both its existence check and its DELETE on ``triggered = 0``, so for a
fired mirror it returns ``False`` and the row is never removed. ``acknowledge_alarm``
(``:179-199``) deletes by id with no triggered guard — the only accessor that
would work — yet ``AppHandlerContext`` (``core/app/app_manager.py:363-393``)
exposes no such delegate. Each fire therefore strands one dead ``[cron:<id>]``
row; because ``get_triggered_alarms`` (``:200-215``) is unbounded, every rebuilt
context keeps emitting the compact "awaiting acknowledgement" line for a job
that already re-armed (``build_alarm_notification``, ``:40-47``).

Observation smokes, no DB or network: (1) structural — inspect the drop helper,
the two core accessors, the missing delegate and the unbounded fetch;
(2) functional — drive the real ``_drop_mirror_alarm`` with a recording context
holding a fired mirror and READ that ``cancel_alarm`` fails while the working
``acknowledge_alarm`` would succeed; then watch the stranded id render as a
permanent reminder. Pinned as a KNOWN BASELINE (agent.md: observe, don't assert)
so a fix that delegates ``acknowledge_alarm`` flips these facts.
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


def test_drop_mirror_uses_guarded_cancel_and_ignores_result() -> None:
    """KNOWN BASELINE (#328): the helper calls cancel_alarm, not acknowledge."""
    src = inspect.getsource(cron._drop_mirror_alarm)
    assert "ctx.cancel_alarm(str(alarm_id), agent_id)" in src
    assert "acknowledge_alarm" not in src
    # The re-arm path drops the old mirror the same way.
    assert "_drop_mirror_alarm(ctx, agent_id, job)" in inspect.getsource(cron._check_jobs)


def test_cancel_is_triggered_gated_but_acknowledge_is_not() -> None:
    """KNOWN BASELINE (#328): only the undelegated accessor can delete a fired row."""
    assert "triggered = 0" in inspect.getsource(AlarmService.cancel_alarm)
    ack_src = inspect.getsource(AlarmService.acknowledge_alarm)
    assert "triggered = 0" not in ack_src
    assert "DELETE FROM agent_alarms WHERE id = ?" in ack_src
    # No AppHandlerContext delegate exists for that working accessor.
    assert "acknowledge_alarm" not in inspect.getsource(AppHandlerContext)


def test_triggered_fetch_is_unbounded() -> None:
    """KNOWN BASELINE (#328): every stranded row is re-read each rebuild."""
    src = inspect.getsource(AlarmService.get_triggered_alarms)
    assert "triggered = 1" in src
    assert "LIMIT" not in src


def test_fired_mirror_survives_rearm_but_acknowledge_would_clear_it() -> None:
    """KNOWN BASELINE (#328): cancel fails on a fired mirror; the row leaks."""
    ctx = _Ctx([{"id": CRON_ID, "message": f"[cron:{CRON_ID}] job: tick", "triggered": 1}])
    job = {"id": "job-1", "alarm_id": CRON_ID}

    cron._drop_mirror_alarm(ctx, AGENT, job)

    # cancel_alarm was attempted but could not match a triggered=0 row.
    assert ctx.cancel_calls == [(CRON_ID, AGENT)]
    assert [r["id"] for r in ctx.rows] == [CRON_ID]  # phantom survives

    # The accessor that is not delegated is the one that would clean it up.
    assert ctx.acknowledge_alarm(CRON_ID, AGENT) is True
    assert ctx.rows == []


def test_phantom_id_renders_as_a_permanent_awaiting_reminder() -> None:
    """KNOWN BASELINE (#328): the stranded id is re-emitted, message lost."""
    banner = build_alarm_notification([], [CRON_ID])
    assert "[Alarm Ringing!]" not in banner
    assert "awaiting acknowledgement" in banner
    assert CRON_ID in banner
