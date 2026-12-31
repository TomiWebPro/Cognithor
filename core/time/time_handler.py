from __future__ import annotations

import datetime
from typing import TYPE_CHECKING, Optional

from core.app.app_manager import AppHandler
# Issue #114: the __time__ tab is persistent, so every pending-alarm line and
# every message char is paid on EVERY context rebuild. Issue #204: reuse the
# very same caps for the fresh ringing banner so the two surfaces cannot drift.
from core.time.alarm_service import (
    ALARM_MSG_CAP as _PENDING_MSG_CAP,
    ALARM_NOTICE_CAP as _PENDING_ALARM_CAP,
)

if TYPE_CHECKING:
    from core.time.time_service import TimeService
    from core.time.alarm_service import AlarmService


class TimeHandler(AppHandler):
    def __init__(self, time_svc: TimeService, alarm_svc: Optional[AlarmService] = None):
        self._time_svc = time_svc
        self._alarm_svc = alarm_svc

    def generate_interface(
        self,
        params: dict,
        tab_label: Optional[str] = None,
    ) -> str:
        agent_id = params.get("agent_id", "")
        agent_time = self._time_svc.now()
        real_time = datetime.datetime.now(datetime.timezone.utc)
        cfg = self._time_svc.get_config()

        time_str = agent_time.strftime('%Y-%m-%d %H:%M:%S UTC')
        iso_example = agent_time.strftime('%Y-%m-%dT%H:%M:%SZ')
        iso_hint = f"<YYYY-MM-DDTHH:MM:SSZ e.g. {iso_example}>"
        label = f" ({tab_label})" if tab_label else ""
        ratio = cfg.ratio

        # Issue #043: keep only the live state (time/ratio/alarms) plus a
        # compact, single-line command hint. The former multi-line prose and
        # full help blocks were static and paid on every context rebuild.
        # Command forms stay byte-for-byte compatible with the shared
        # simulator/runner parser (core.agent.command_input).
        if ratio == 1.0:
            lines = [
                f"[Time]{label}",
                f"  Now: {time_str} (ISO: {iso_example})",
                f'  Commands: set_alarm {{"command":"set_alarm","time":"{iso_hint}","message":"..."}} | '
                'acknowledge_alarm {"command":"acknowledge_alarm","alarm_id":"..."} | '
                'wait {"command":"wait","duration":<seconds>} | '
                f'wait_until {{"command":"wait_until","time":"{iso_hint}"}}',
            ]
        else:
            if ratio > 1.0:
                speed = f"{ratio}x faster"
            else:
                speed = f"{1/ratio:.1f}x slower"

            lines = [
                f"[Time]{label}",
                f"  Agent time: {time_str} (ISO: {iso_example}, {speed} than human)",
                f"  Human UTC:  {real_time.strftime('%Y-%m-%d %H:%M:%S UTC')}",
                f'  Commands: set_alarm {{"command":"set_alarm","time":"{iso_hint}","message":"...","time_type":"agent|real"}} | '
                'acknowledge_alarm {"command":"acknowledge_alarm","alarm_id":"..."} | '
                'wait {"command":"wait","duration":<seconds>,"time_type":"agent|real"} | '
                f'wait_until {{"command":"wait_until","time":"{iso_hint}","time_type":"agent|real"}}',
            ]

        # Issue #334: one canonical line naming the last clock change, so the
        # rebuilt context explains why alarms fired / the date changed. The
        # values are read from TimeService.last_change (in-memory, written by
        # set_config — the single funnel for REST + both set_time commands),
        # never a rendered tab body. Absent before any change: no line.
        last = None
        get_last = getattr(self._time_svc, "get_last_change", None)
        if callable(get_last):
            try:
                last = get_last()
            except Exception:
                last = None
        if last is None:
            last = getattr(self._time_svc, "last_change", None)
        if isinstance(last, dict) and last:
            lines.append(
                f"  Last change: real_epoch={last.get('real_epoch')} "
                f"agent_epoch={last.get('agent_epoch')} ratio={last.get('ratio')}"
            )

        if self._alarm_svc and agent_id:
            total = self._alarm_svc.count_pending_alarms(agent_id)
            if total:
                lines.append("")
                lines.append("  Pending Alarms:")
                # Cap the rows fetched as well as the rows rendered (issue #114).
                pending = self._alarm_svc.get_pending_alarms(
                    agent_id, limit=_PENDING_ALARM_CAP
                )
                for a in pending:
                    msg = a.get("message", "") or "(no message)"
                    if len(msg) > _PENDING_MSG_CAP:
                        msg = msg[:_PENDING_MSG_CAP] + "…"
                    lines.append(f"    - {a['alarm_time']} | {msg} | id={a['id']}")
                hidden = total - len(pending)
                if hidden > 0:
                    lines.append(f"    ... ({hidden} more pending alarms)")

        return "\n".join(lines)

    def execute(self, params: dict) -> dict:
        return {"success": True, "type": "system_time"}
