"""``reminder.check`` fires every agent alarm mid-turn but reports only its own (#324).

``apps/reminder/handler.py:235`` calls ``ctx.check_due_alarms(agent_id)`` — an
agent-wide, stateful dispatch (``core/time/alarm_service.py:152-173`` flips
``triggered = 1`` for *all* due alarms) — then filters the returned rows to
``[reminder]``-tagged ones at ``:236-237``. Plain ``set_alarm`` and ``[cron:]``
mirror alarms have their ``triggered`` transition consumed by this app, but
neither the result, a tab nor a past action mentions them. The canonical
collector already ran at turn start (``runner.py:119`` / ``simulator.py:406``),
so those other alarms can only ever render as the compact "awaiting
acknowledgement: <bare id>" form — their message and acknowledge affordance
are lost to a human stepping through the simulator.

Observation smokes, no DB or network: (1) structural — inspect ``_check_reminders``
and ``AlarmService.check_alarms``; (2) functional — drive the real
``_check_reminders`` with a recording context holding one due reminder and one
due plain alarm, and READ which alarm the result exposes and which one it
silently flips. Structural facts only: alarm ids/messages we injected, never
wording snapshots or timestamps. Pinned as a KNOWN BASELINE so a fix that makes
the check read-only flips these facts.
"""

from __future__ import annotations

import datetime
import inspect

from app_check import ROOT  # puts ROOT on sys.path
from apps.reminder import handler as reminder
from core.time.alarm_service import AlarmService, build_alarm_notification

AGENT = "agent-324"
PAST = "2000-01-01T00:00:00+00:00"
REM = "[reminder] take pills"
PLAIN = "plain alert"
NOW = datetime.datetime(2000, 1, 2, tzinfo=datetime.timezone.utc)


class _Ctx:
    """Recording stand-in for AppHandlerContext's alarm API."""

    def __init__(self, rows: list[dict]) -> None:
        self.rows = [dict(r) for r in rows]
        self.check_calls: list[str] = []

    def check_due_alarms(self, agent_id: str) -> list[dict]:
        # Mirrors AlarmService.check_alarms: consume every due row's transition.
        self.check_calls.append(agent_id)
        fired: list[dict] = []
        for r in self.rows:
            if not r.get("triggered"):
                r["triggered"] = 1
                fired.append(dict(r))
        return fired

    def get_triggered_alarms(self, agent_id: str) -> list[dict]:
        return [dict(r) for r in self.rows if r.get("triggered")]

    def get_pending_alarms(self, agent_id: str) -> list[dict]:
        return [dict(r) for r in self.rows if not r.get("triggered")]

    def list_alarms(self, agent_id: str) -> list[dict]:
        return [dict(r) for r in self.rows]


def _rows() -> list[dict]:
    return [
        {"id": "rem-1", "message": REM, "alarm_time": PAST, "triggered": 0},
        {"id": "alarm-1", "message": PLAIN, "alarm_time": PAST, "triggered": 0},
    ]


def test_check_calls_agent_wide_dispatch_then_filters_to_reminders() -> None:
    """KNOWN BASELINE (#324): the app drives an agent-wide firing itself."""
    src = inspect.getsource(reminder._check_reminders)
    assert "ctx.check_due_alarms(agent_id)" in src
    assert 'startswith(_REMINDER_TAG)' in src
    alarm_src = inspect.getsource(AlarmService.check_alarms)
    assert "UPDATE agent_alarms SET triggered = 1" in alarm_src


def test_reminder_check_consumes_the_plain_alarm_invisibly() -> None:
    """KNOWN BASELINE (#324): both fire; only the reminder is reported."""
    ctx = _Ctx(_rows())
    result = reminder._check_reminders(ctx, AGENT, 300, 5, NOW)

    # The app consumed an agent-wide transition, not just its own tag.
    assert ctx.check_calls == [AGENT]
    plain = next(r for r in ctx.rows if r["id"] == "alarm-1")
    assert plain["triggered"] == 1

    # Only the tagged reminder surfaces in the result and its tabs.
    assert result["fired_count"] == 1
    assert result["fired"][0]["alarm_id"] == "rem-1"
    assert result["fired"][0]["message"] == "take pills"
    tabs = result.get("_open_tabs", [])
    assert len(tabs) == 1
    assert PLAIN not in str(result)
    assert "alarm-1" not in str(result)


def test_consumed_plain_alarm_can_only_render_as_a_compact_reminder() -> None:
    """KNOWN BASELINE (#324): the stealer leaves no message for the collector."""
    ctx = _Ctx(_rows())
    reminder._check_reminders(ctx, AGENT, 300, 5, NOW)

    # The canonical collector now sees no fresh alarm for the plain one.
    banner = build_alarm_notification([], ["alarm-1"])
    assert "[Alarm Ringing!]" not in banner
    assert PLAIN not in banner
    assert "awaiting acknowledgement" in banner
    assert "alarm-1" in banner
