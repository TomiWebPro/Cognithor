"""Recurring jobs driven by the agent's own simulated clock.

Extension-only: the only core import is AppHandler. The clock comes from the
authoritative ``ctx.agent_now()`` and each job's next fire time is mirrored as
a real core alarm via ``ctx.set_alarm`` (tagged ``[cron:<id>]``), so pending
schedules show up in the canonical ``__time__`` tab and the 1s AlarmScheduler
can wake an idle agent. Job metadata lives in the agent+app-scoped record store
from ``ctx.app_store``. No private ``_svc`` handle and no hardcoded core SQL
remain in this app (issue #133). A shared recurring-alarm helper is still
requested in proposals/_lib-requests.md.
"""
from __future__ import annotations

import datetime
import math
import uuid
from typing import Optional

from apps._lib.interface import (
    app_header,
    error_line,
    join_lines,
    not_executed,
    tab_result,
)
from apps._lib.output import cap_lines
from core.app.app_manager import AppHandler

_MAX_INTERVAL = 30 * 24 * 3600  # 30 days
_DEFAULT_MAX_JOBS = 50
_MAX_MAX_JOBS = 200
_DEFAULT_MAX_FIRES = 5
_MAX_MAX_FIRES = 20
_DEFAULT_MAX_WAIT = 300
_MAX_MAX_WAIT = 3600
_MAX_INTERFACE_LINES = 50
_MAX_NAME = 120
_MAX_MESSAGE = 2000

# Issue #266: fired-job messages duplicate the same (already 80-char-capped)
# alarm text rendered in the always-open __time__ tab. Cap the interface to
# the same 80-char preview; full text stays in storage and execute results.
_MESSAGE_PREVIEW_CHARS = 80


def _preview_message(message) -> str:
    text = str(message or "")
    if len(text) <= _MESSAGE_PREVIEW_CHARS:
        return text
    return text[:_MESSAGE_PREVIEW_CHARS] + f"... ({len(text)} chars)"


_CRON_TAG = "[cron:"


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _parse_interval(value) -> tuple[int | None, str | None]:
    if isinstance(value, (int, float)):
        seconds = int(value)
    else:
        raw = str(value or "").strip().lower()
        if not raw:
            return None, "interval is required"
        units = {"s": 1, "m": 60, "h": 3600, "d": 86400}
        if raw[-1] in units:
            try:
                seconds = int(float(raw[:-1]) * units[raw[-1]])
            except ValueError:
                return None, f"Invalid interval: {value}"
        else:
            try:
                seconds = int(float(raw))
            except ValueError:
                return None, f"Invalid interval: {value}"
    if seconds < 1 or seconds > _MAX_INTERVAL:
        return None, f"Interval must be between 1s and {_MAX_INTERVAL}s"
    return seconds, None


from apps._lib.schedule import iso_seconds as _fmt


def _now(ctx) -> datetime.datetime:
    """Authoritative agent clock via core; real UTC only as a last resort."""
    return ctx.agent_now() or datetime.datetime.now(datetime.timezone.utc)


def _mirror_alarm(ctx, agent_id: str, job: dict, next_run: datetime.datetime) -> Optional[str]:
    """Mirror a job's next fire time into the canonical `__time__` tab.

    The tagged core alarm is what the 1s AlarmScheduler sees, so a pending cron
    job is visible to a human and can wake an idle agent — the two notions of
    "scheduled time" can no longer silently disagree.
    """
    message = f"{_CRON_TAG}{job['id']}] {job['name']}: {job['message']}"
    return ctx.set_alarm(agent_id, _fmt(next_run), message=message)


def _drop_mirror_alarm(ctx, agent_id: str, job: dict) -> None:
    alarm_id = job.get("alarm_id")
    if alarm_id:
        # Issue #328: cancel only removes pending mirrors; a mirror that
        # already fired (triggered = 1) would leak a phantom row per re-arm.
        # Fall back to acknowledgement, which deletes by id. getattr keeps
        # older stub contexts working.
        if not ctx.cancel_alarm(str(alarm_id), agent_id):
            acknowledge = getattr(ctx, "acknowledge_alarm", None)
            if callable(acknowledge):
                acknowledge(str(alarm_id), agent_id)


def _job_summary(row: dict) -> dict:
    _msg = str(row.get("message") or "")
    if len(_msg) > 80:
        _msg = _msg[:80] + f"... ({len(str(row.get('message') or ''))} chars)"
    return {
        "id": str(row.get("id") or ""),
        "name": str(row.get("name") or ""),
        "message": _msg,
        "interval_seconds": int(row.get("interval_seconds") or 0),
        "next_run": str(row.get("next_run") or ""),
        "last_run": str(row["last_run"] or "") if row.get("last_run") else None,
        "run_count": int(row.get("run_count") or 0),
        "enabled": bool(row.get("enabled")),
    }


def _sorted_jobs(store) -> list[dict]:
    jobs = store.all()
    jobs.sort(key=lambda r: str(r.get("next_run") or ""))
    return jobs


def _list_jobs(store, agent_id: str, limit: int) -> list[dict]:
    return [_job_summary(r) for r in _sorted_jobs(store)[:limit]]


def _create_job(ctx, store, agent_id: str, name: str, message: str, interval,
                enabled: bool, max_jobs: int) -> dict:
    seconds, err = _parse_interval(interval)
    if err:
        return {"success": False, "error": err, "action": "create"}
    name = (name or "").strip()[:_MAX_NAME] or "job"
    message = (message or "")[:_MAX_MESSAGE]

    if len(store.all()) >= max_jobs:
        return {
            "success": False,
            "error": f"Job limit reached ({max_jobs}). Cancel a job first.",
            "action": "create",
        }

    now = _now(ctx)
    next_run = now + datetime.timedelta(seconds=seconds)
    job_id = uuid.uuid4().hex[:8]
    alarm_id = _mirror_alarm(ctx, agent_id, {"id": job_id, "name": name, "message": message},
                             next_run) if enabled else None
    store.put(job_id, {
        "id": job_id, "name": name, "message": message,
        "interval_seconds": seconds, "next_run": _fmt(next_run), "last_run": None,
        "run_count": 0, "enabled": bool(enabled), "alarm_id": alarm_id,
        "created_at": now.isoformat(),
    })
    return {
        "success": True,
        "action": "create",
        "agent_id": agent_id,
        "job": {"id": job_id, "name": name, "message": message,
                "interval_seconds": seconds, "next_run": _fmt(next_run),
                "enabled": bool(enabled)},
        "agent_time": _fmt(now),
        "past_action_summary": f"Created cron job '{name}' every {seconds}s -> first {_fmt(next_run)}",
    }


def _cancel_job(ctx, store, agent_id: str, job_id: str) -> dict:
    job_id = (job_id or "").strip()
    if not job_id:
        return {"success": False, "error": "job_id is required for cancel", "action": "cancel"}
    job = store.get(job_id)
    if job is None:
        return {"success": False, "error": f"Job '{job_id}' not found", "action": "cancel"}
    _drop_mirror_alarm(ctx, agent_id, job)
    store.delete(job_id)
    return {
        "success": True,
        "action": "cancel",
        "agent_id": agent_id,
        "job_id": job_id,
        "past_action_summary": f"Cancelled cron job {job_id}",
    }


def _check_jobs(ctx, store, agent_id: str, max_fires: int, max_wait: int) -> dict:
    now = _now(ctx)
    now_s = _fmt(now)
    jobs = _sorted_jobs(store)
    due = [j for j in jobs if j.get("enabled") and str(j.get("next_run") or "") <= now_s][:max_fires]
    fired: list[dict] = []
    for job in due:
        interval = max(1, int(job.get("interval_seconds") or 1))
        old_next = datetime.datetime.fromisoformat(str(job["next_run"]))
        if old_next.tzinfo is None:
            old_next = old_next.replace(tzinfo=datetime.timezone.utc)
        # Jump whole intervals so a long-idle job does not loop.
        steps = max(1, int(math.floor((now - old_next).total_seconds() / interval)) + 1)
        new_next = old_next + datetime.timedelta(seconds=steps * interval)
        _drop_mirror_alarm(ctx, agent_id, job)
        job["alarm_id"] = _mirror_alarm(ctx, agent_id, job, new_next)
        job["next_run"] = _fmt(new_next)
        job["last_run"] = now_s
        job["run_count"] = int(job.get("run_count") or 0) + 1
        store.put(str(job["id"]), job)
        fired.append({
            "id": str(job["id"]),
            "name": str(job.get("name") or ""),
            "message": str(job.get("message") or ""),
            "fired_at": now_s,
            "next_run": _fmt(new_next),
            "run_count": job["run_count"],
        })

    # Issue #296: reuse the already-loaded jobs — the fire loop persisted
    # the same mutated dicts, so a second full store read is redundant.
    jobs_sorted = sorted(jobs, key=lambda r: str(r.get("next_run") or ""))
    remaining = [j for j in jobs_sorted if j.get("enabled")]
    wait_seconds = None
    if remaining:
        nxt = datetime.datetime.fromisoformat(str(remaining[0]["next_run"]))
        if nxt.tzinfo is None:
            nxt = nxt.replace(tzinfo=datetime.timezone.utc)
        wait_seconds = _clamp_int(math.ceil((nxt - now).total_seconds()), 1, 1, max_wait)

    result = {
        "success": True,
        "action": "check",
        "agent_id": agent_id,
        "agent_time": now_s,
        "fired": fired,
        "fired_count": len(fired),
        "next_run_in_seconds": wait_seconds,
        "jobs": [_job_summary(r) for r in jobs_sorted[:_MAX_INTERFACE_LINES]],
        "past_action_summary": (
            f"Cron check at {now_s}: fired {len(fired)} job(s)"
            + (f", next in {wait_seconds}s" if wait_seconds else "")
        ),
    }
    if wait_seconds is not None:
        result["_wait_seconds"] = wait_seconds
    if fired:
        result["_open_tabs"] = [{
            "app_id": "cron_job",
            "tab_label": f"Fired: {f['name']}",
            "params": {"agent_id": agent_id, "fired": f},
        } for f in fired]
    return result


def execute_cron_job(ctx, agent_id: str, params: dict, app_config: dict) -> dict:
    max_jobs = _clamp_int(app_config.get("max_jobs", _DEFAULT_MAX_JOBS), _DEFAULT_MAX_JOBS, 1, _MAX_MAX_JOBS)
    max_fires = _clamp_int(app_config.get("max_fires_per_check", _DEFAULT_MAX_FIRES), _DEFAULT_MAX_FIRES, 1, _MAX_MAX_FIRES)
    max_wait = _clamp_int(app_config.get("max_wait_seconds", _DEFAULT_MAX_WAIT), _DEFAULT_MAX_WAIT, 1, _MAX_MAX_WAIT)

    if not agent_id:
        return {"success": False, "error": "agent_id is required"}
    store = ctx.app_store(agent_id, "cron_job")
    if store is None:
        return {"success": False, "error": "Cron service unavailable (no handler context)"}

    action = str(params.get("action") or "list").lower()
    if action in ("create", "schedule"):
        return _create_job(
            ctx, store, agent_id, params.get("name", ""), params.get("message", ""),
            params.get("interval", "5m"), bool(params.get("enabled", True)), max_jobs,
        )
    if action in ("cancel", "delete", "remove"):
        return _cancel_job(ctx, store, agent_id, params.get("job_id", ""))
    if action in ("check", "tick", "run"):
        return _check_jobs(ctx, store, agent_id, max_fires, max_wait)

    jobs = _list_jobs(store, agent_id, _MAX_INTERFACE_LINES)
    return {
        "success": True,
        "action": "list",
        "agent_id": agent_id,
        "agent_time": _fmt(_now(ctx)),
        "jobs": jobs,
        "job_count": len(jobs),
        "past_action_summary": f"Listed {len(jobs)} cron job(s)",
    }


def generate_cron_job_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    lines = [app_header("cron_job", tab_label), ""]

    if result is None:
        result = tab_result(params)

    fired = params.get("fired") or (result or {}).get("fired")
    if fired:
        f = fired[0] if isinstance(fired, list) else fired
        lines.append(f"  Fired: {f.get('name', '')} at {f.get('fired_at', '')}")
        if f.get("message"):
            lines.append(f"  Message: {_preview_message(f.get('message', ''))}")
        lines.append(f"  Next run: {f.get('next_run', '')}  (runs: {f.get('run_count', 0)})")
        lines.append("")
        return join_lines(lines[:_MAX_INTERFACE_LINES])

    jobs = (result or {}).get("jobs") if result else None
    if jobs is None:
        jobs = params.get("jobs", [])
    if jobs:
        active = sum(1 for j in jobs if j.get("enabled"))
        lines.append(f"  Jobs: {active} enabled / {len(jobs)} total")
        if (result or {}).get("agent_time"):
            lines.append(f"  Agent time: {result['agent_time']}")
        lines.append("")
        for j in jobs[:3]:
            flag = "" if j.get("enabled") else " [disabled]"
            lines.append(
                f"  {j.get('id', '')} {j.get('name', '')}{flag} "
                f"every {j.get('interval_seconds', 0)}s"
            )
            lines.append(f"    next={j.get('next_run', '')} runs={j.get('run_count', 0)}")
        if len(jobs) > 3:
            lines.append(f"  ... (+{len(jobs) - 3} more jobs — execute {{'action':'list'}})")
    else:
        lines.append("  No recurring jobs. Create with "
                     '{"action": "create", "name": "...", "message": "...", "interval": "<number><s|m|h|d>"}.')

    if result and result.get("success") and result.get("action") == "check":
        lines.append("")
        lines.append(f"  Last check: fired {result.get('fired_count', 0)}"
                     + (f", next in {result.get('next_run_in_seconds')}s"
                        if result.get("next_run_in_seconds") else ""))
    elif result and not result.get("success"):
        lines.append(error_line(result))
    elif result is None:
        lines.append(not_executed('Run execute with {"action": "list"|"create"|"check"|"cancel"}.'))

    # Issue #564: shared line-cap helper; rendered marker is unchanged.
    return join_lines(cap_lines(lines, _MAX_INTERFACE_LINES))


class CronJobHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_cron_job_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        if self.ctx is None:
            return {
                "success": False,
                "error": "Cron service unavailable (no handler context)",
                "past_action_summary": "Cron job failed: no handler context",
            }
        app_config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        result = execute_cron_job(self.ctx, params.get("agent_id", ""), params, app_config)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label and result.get("success"):
            if result.get("action") == "check" and result.get("fired"):
                result.pop("jobs", None)  # tab params already carry the full list
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [{
                "app_id": "cron_job",
                "tab_label": tab_label,
                "params": {"result": stored},
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or f"Cron action {params.get('action', 'list')}"
        return f"Cron job failed: {result.get('error', 'unknown error')}"
