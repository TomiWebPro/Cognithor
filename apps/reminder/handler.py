"""Human-friendly reminders layered on the built-in agent alarm system.

Extension-only: the only core import is AppHandler. Reminders are ordinary rows
in the core-owned `agent_alarms` table, tagged with a small marker so this app
can list/cancel its own without owning a second store. All reads/writes and the
agent clock now go through the controlled ``AppHandlerContext`` alarm API
(issue #123), which delegates to the authoritative core TimeService /
AlarmService; this app no longer touches a private ``_svc`` handle or SQL.
"""
from __future__ import annotations

import datetime
import math
from typing import Optional

from apps._lib.interface import (
    app_header,
    error_line,
    join_lines,
    not_executed,
    status_open,
    tab_result,
)
from core.app.app_manager import AppHandler

_REMINDER_TAG = "[reminder] "
_MAX_DELAY = 30 * 24 * 3600  # 30 days
_DEFAULT_MAX_REMINDERS = 50
_MAX_MAX_REMINDERS = 100
_DEFAULT_MAX_MESSAGE = 300
_MAX_MAX_MESSAGE = 2000
_DEFAULT_MAX_WAIT = 300
_MAX_MAX_WAIT = 3600
_MAX_INTERFACE_LINES = 50

# Issue #266: the same alarm message is already rendered (capped at 80 chars)
# in the always-open __time__ tab. Re-rendering it at full length here (up to
# 2000 chars x 25 rows) duplicates that content and defeats the per-turn
# budget. Cap both message sites to the same 80-char preview; full text stays
# in storage, execute results and list actions.
_MESSAGE_PREVIEW_CHARS = 80


def _preview_message(message) -> str:
    text = str(message or "")
    if len(text) <= _MESSAGE_PREVIEW_CHARS:
        return text
    return text[:_MESSAGE_PREVIEW_CHARS] + f"... ({len(text)} chars)"


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))




from apps._lib.schedule import iso_seconds as _fmt


def _parse_delay(value) -> tuple[int | None, str | None]:
    """Parse 'in: 10m', '10m', '2h 30m', '30s', '1d' or bare integer seconds."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        seconds = int(value)
    else:
        raw = str(value or "").strip().lower()
        # allow the 'in:' / 'in ' phrasing from the queue spec
        for lead in ("in:", "in "):
            if raw.startswith(lead):
                raw = raw[len(lead):].strip()
        if not raw:
            return None, "delay is required (use 'in: 10m' or 'at: <ISO datetime>')"
        units = {"s": 1, "sec": 1, "secs": 1, "m": 60, "min": 60, "mins": 60,
                 "h": 3600, "hr": 3600, "hrs": 3600, "d": 86400, "day": 86400, "days": 86400}
        seconds = 0
        token = ""
        matched = False
        idx = 0
        while idx < len(raw):
            ch = raw[idx]
            if ch.isdigit() or ch == ".":
                token += ch
                idx += 1
                continue
            j = idx
            while j < len(raw) and raw[j].isalpha():
                j += 1
            unit = raw[idx:j]
            if not token or not unit or unit not in units:
                return None, f"Invalid delay: {value!r}"
            try:
                seconds += int(float(token) * units[unit])
            except ValueError:
                return None, f"Invalid delay: {value!r}"
            token = ""
            matched = True
            idx = j
            while idx < len(raw) and raw[idx] in " ,":
                idx += 1
        if token:  # trailing bare number = seconds
            try:
                seconds += int(float(token))
            except ValueError:
                return None, f"Invalid delay: {value!r}"
            matched = True
        if not matched:
            return None, f"Invalid delay: {value!r}"
    if seconds < 1 or seconds > _MAX_DELAY:
        return None, f"Delay must be between 1s and {_MAX_DELAY}s"
    return seconds, None


def _parse_at(value, now: datetime.datetime) -> tuple[datetime.datetime | None, str | None]:
    raw = str(value or "").strip()
    if raw.lower().startswith("at:"):
        raw = raw[3:].strip()
    if not raw:
        return None, "at datetime is required"
    try:
        due = datetime.datetime.fromisoformat(raw)
    except ValueError:
        return None, f"Invalid datetime: {value!r}"
    if due.tzinfo is None:
        due = due.replace(tzinfo=datetime.timezone.utc)
    if due <= now:
        return None, "Reminder time is in the past"
    return due, None


def _strip_tag(message) -> str:
    text = str(message or "")
    return text[len(_REMINDER_TAG):] if text.startswith(_REMINDER_TAG) else text


def _summary(row, triggered: Optional[bool] = None) -> dict:
    return {
        "alarm_id": str(row.get("id") or ""),
        "message": _strip_tag(row.get("message")),
        "due_at": str(row.get("alarm_time") or ""),
        "triggered": bool(row["triggered"]) if "triggered" in row else bool(triggered),
    }


def _tagged(ctx, agent_id: str, kind: str) -> list[dict]:
    """Reminder-owned alarms read through the authoritative core API.

    ``kind`` selects pending / triggered / all. Tag filtering stays in the app
    (it is reminder-specific); all SQL and core-table access live in core.
    """
    if kind == "pending":
        rows = ctx.get_pending_alarms(agent_id)
    elif kind == "triggered":
        rows = ctx.get_triggered_alarms(agent_id)
    else:
        rows = ctx.list_alarms(agent_id)
    return [r for r in rows if str(r.get("message") or "").startswith(_REMINDER_TAG)]


def _by_due(row) -> str:
    return str(row.get("alarm_time") or "")


def _pending_count(ctx, agent_id: str, now: datetime.datetime) -> int:
    return sum(1 for r in _tagged(ctx, agent_id, "pending")
               if _by_due(r) > _fmt(now))


def _set_reminder(ctx, agent_id: str, message, delay, at,
                  max_reminders: int, max_message: int, now: datetime.datetime) -> dict:
    text = str(message or "").strip()
    if not text:
        return {"success": False, "error": "message is required for set", "action": "set"}
    text = text[:max_message]

    if at:
        due, err = _parse_at(at, now)
        if err:
            return {"success": False, "error": err, "action": "set"}
    else:
        seconds, err = _parse_delay(delay)
        if err:
            return {"success": False, "error": err, "action": "set"}
        due = now + datetime.timedelta(seconds=seconds or 0)

    if _pending_count(ctx, agent_id, now) >= max_reminders:
        return {
            "success": False,
            "error": f"Reminder limit reached ({max_reminders}). Cancel one first.",
            "action": "set",
        }

    # Delegate to the authoritative AlarmService: real-UTC created_at, core
    # id generation and owner-scoped insert instead of raw SQL (issue #123).
    alarm_id = ctx.set_alarm(agent_id, _fmt(due), message=_REMINDER_TAG + text)
    if not alarm_id:
        return {"success": False, "error": "Reminder time is in the past", "action": "set"}
    seconds_until = max(0, math.ceil((due - now).total_seconds()))
    return {
        "success": True,
        "action": "set",
        "agent_id": agent_id,
        "alarm_id": alarm_id,
        "message": text,
        "due_at": _fmt(due),
        "seconds_until": seconds_until,
        "agent_time": _fmt(now),
        "past_action_summary": f"Reminder '{text}' set for {_fmt(due)} (in {seconds_until}s)",
    }


def _list_reminders(ctx, agent_id: str, limit: int, now: datetime.datetime) -> dict:
    rows = sorted(_tagged(ctx, agent_id, "all"), key=_by_due)[:limit]
    reminders = [_summary(r) for r in rows]
    return {
        "success": True,
        "action": "list",
        "agent_id": agent_id,
        "agent_time": _fmt(now),
        "reminders": reminders,
        "reminder_count": len(reminders),
        "past_action_summary": f"Listed {len(reminders)} reminder(s)",
    }


def _cancel_reminder(ctx, agent_id: str, alarm_id: str) -> dict:
    alarm_id = str(alarm_id or "").strip()
    if not alarm_id:
        return {"success": False, "error": "alarm_id is required for cancel", "action": "cancel"}
    live = [r for r in _tagged(ctx, agent_id, "pending") if str(r.get("id")) == alarm_id]
    if not live or not ctx.cancel_alarm(alarm_id, agent_id):
        return {"success": False, "error": f"Reminder '{alarm_id}' not found", "action": "cancel"}
    return {
        "success": True,
        "action": "cancel",
        "agent_id": agent_id,
        "alarm_id": alarm_id,
        "past_action_summary": f"Cancelled reminder {alarm_id}",
    }


def _check_reminders(ctx, agent_id: str, max_wait: int, limit: int,
                     now: datetime.datetime) -> dict:
    now_s = _fmt(now)
    # Authoritative firing scoped to this app's tag (issue #324): firing the
    # agent-wide check here would flip triggered = 1 for every due alarm of
    # the agent while this tab reports only reminder-tagged ones, consuming
    # foreign banners invisibly. Fall back to the wide check only on contexts
    # that predate the delegate.
    check_tagged = getattr(ctx, "check_due_tagged_alarms", None)
    if callable(check_tagged):
        fired_fresh = check_tagged(agent_id, _REMINDER_TAG)
    else:
        fired_fresh = ctx.check_due_alarms(agent_id)
    fresh_ids = {str(a["id"]) for a in fired_fresh
                 if str(a.get("message") or "").startswith(_REMINDER_TAG)}

    # Mirror AgentRunner: surface both freshly-due and already-triggered
    # reminders (the background daemon may have fired one before this check).
    triggered_rows = sorted(_tagged(ctx, agent_id, "triggered"),
                            key=_by_due, reverse=True)[:limit]
    fired = []
    for r in triggered_rows:
        fired.append({
            **_summary(r, triggered=True),
            "fired_at": now_s if str(r["id"]) in fresh_ids else _by_due(r),
        })

    pending = sorted(_tagged(ctx, agent_id, "pending"), key=_by_due)
    next_in = None
    if pending:
        nxt = datetime.datetime.fromisoformat(_by_due(pending[0]))
        if nxt.tzinfo is None:
            nxt = nxt.replace(tzinfo=datetime.timezone.utc)
        next_in = _clamp_int(math.ceil((nxt - now).total_seconds()), 1, 1, max_wait)

    # Issue #439: reminder_count must count the returned reminders list,
    # not the fired subset (the list action already does this correctly).
    all_reminders = _list_reminders(ctx, agent_id, limit, now)["reminders"]
    result = {
        "success": True,
        "action": "check",
        "agent_id": agent_id,
        "agent_time": now_s,
        "fired": fired,
        "fired_count": len(fired),
        "next_in_seconds": next_in,
        "reminders": all_reminders,
        "reminder_count": len(all_reminders),
        "past_action_summary": (
            f"Reminder check at {now_s}: {len(fired)} due"
            + (f", next in {next_in}s" if next_in else "")
        ),
    }
    if next_in is not None:
        result["_wait_seconds"] = next_in
    if fired:
        result["_open_tabs"] = [{
            "app_id": "reminder",
            "tab_label": f"Due: {f['message'][:24]}",
            "params": {"agent_id": agent_id, "fired": f},
        } for f in fired]
    return result


def execute_reminder(ctx, agent_id: str, params: dict, app_config: dict) -> dict:
    max_reminders = _clamp_int(app_config.get("max_reminders", _DEFAULT_MAX_REMINDERS),
                               _DEFAULT_MAX_REMINDERS, 1, _MAX_MAX_REMINDERS)
    max_message = _clamp_int(app_config.get("max_message_chars", _DEFAULT_MAX_MESSAGE),
                             _DEFAULT_MAX_MESSAGE, 40, _MAX_MAX_MESSAGE)
    max_wait = _clamp_int(app_config.get("max_wait_seconds", _DEFAULT_MAX_WAIT),
                          _DEFAULT_MAX_WAIT, 1, _MAX_MAX_WAIT)

    if not agent_id:
        return {"success": False, "error": "agent_id is required"}

    now = ctx.agent_now()
    if now is None:
        return {
            "success": False,
            "error": "Reminder service unavailable (no agent-scoped DB handle in handler context)",
            "past_action_summary": "Reminder failed: no DB handle",
        }

    action = str(params.get("action") or "set").lower()
    if action in ("set", "create", "add"):
        return _set_reminder(
            ctx, agent_id, params.get("message", ""),
            params.get("in", ""), params.get("at", ""), max_reminders, max_message, now,
        )
    if action in ("cancel", "delete", "remove"):
        return _cancel_reminder(ctx, agent_id, params.get("alarm_id", ""))
    if action in ("check", "due", "tick"):
        return _check_reminders(ctx, agent_id, max_wait, _MAX_INTERFACE_LINES // 2, now)
    return _list_reminders(ctx, agent_id, _MAX_INTERFACE_LINES // 2, now)


def generate_reminder_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    lines = [app_header("reminder", tab_label), status_open(), ""]

    if result is None:
        result = tab_result(params)

    fired = params.get("fired") or (result or {}).get("fired")
    if fired:
        f = fired[0] if isinstance(fired, list) else fired
        lines.append(f"  Due: {_preview_message(f.get('message', ''))}  at {f.get('fired_at', '')}")
        lines.append(f"  alarm_id={f.get('alarm_id', '')}  due_at={f.get('due_at', '')}")
        lines.append('  Acknowledge: {"command": "acknowledge_alarm", "alarm_id": "..."}')
        return join_lines(lines[:_MAX_INTERFACE_LINES])

    reminders = (result or {}).get("reminders") if result else None
    if reminders is None:
        reminders = params.get("reminders", [])
    if reminders:
        lines.append(f"  Reminders: {len(reminders)}")
        for r in reminders:
            flag = " (fired)" if r.get("triggered") else ""
            lines.append(f"  {r.get('alarm_id', '')} {_preview_message(r.get('message', ''))}{flag}")
            lines.append(f"    due={r.get('due_at', '')}")
    else:
        lines.append("  No reminders. Set with "
                     '{"action": "set", "in": "10m", "message": "..."}.')

    if result and result.get("success") and result.get("action") in ("set", "check"):
        lines.append("")
        if result.get("due_at"):
            lines.append(f"  Next due: {result['due_at']}"
                         + (f" (in {result['seconds_until']}s)" if result.get("seconds_until") else ""))
        if result.get("next_in_seconds"):
            lines.append(f"  Next in: {result['next_in_seconds']}s")
    elif result and not result.get("success"):
        lines.append(error_line(result))
    elif result is None:
        lines.append(not_executed(
            'Run execute with {"action": "set"|"list"|"check"|"cancel"}.'))

    if len(lines) > _MAX_INTERFACE_LINES:
        lines = lines[:_MAX_INTERFACE_LINES - 1] + [
            f"  ... ({len(lines) - _MAX_INTERFACE_LINES + 1} more lines truncated)"
        ]
    return join_lines(lines)


class ReminderHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_reminder_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        app_config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        result = execute_reminder(self.ctx, params.get("agent_id", ""), params, app_config)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [{
                "app_id": "reminder",
                "tab_label": tab_label,
                "params": {"result": stored},
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or f"Reminder {params.get('action', 'set')}"
        return f"Reminder failed: {result.get('error', 'unknown error')}"
