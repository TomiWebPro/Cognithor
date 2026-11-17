"""Recurring jobs driven by the agent's own simulated clock.

Extension-only: the only core import is AppHandler. Jobs live in a dedicated
app-owned table reached through the agent-scoped DB handle carried by the
injected AppHandlerContext (duck-typed, no import of core internals). A clean
ctx.get_db()/recurring-alarm helper is requested in proposals/_lib-requests.md.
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
    status_open,
)
from core.app.app_manager import AppHandler

_EPOCH = "1970-01-01T00:00:00+00:00"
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


def _get_svc(ctx) -> object | None:
    mgr = getattr(ctx, "_agent_app_mgr", None)
    return getattr(mgr, "_svc", None) if mgr is not None else None


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _ensure_table(svc) -> None:
    svc.execute_script("""
        CREATE TABLE IF NOT EXISTS app_cron_jobs (
            id              TEXT PRIMARY KEY,
            agent_id        TEXT NOT NULL,
            name            TEXT NOT NULL,
            message         TEXT DEFAULT '',
            interval_seconds INTEGER NOT NULL,
            next_run        TEXT NOT NULL,
            last_run        TEXT,
            run_count       INTEGER DEFAULT 0,
            enabled         INTEGER DEFAULT 1,
            created_at      TEXT DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_app_cron_jobs_agent
            ON app_cron_jobs(agent_id, next_run);
    """)


def _agent_now(svc) -> datetime.datetime:
    """Mirror TimeService.now() from the time_config table (no core import)."""
    try:
        cfg = {r["key"]: r["value"] for r in svc.query("SELECT key, value FROM time_config")}
        real_epoch = datetime.datetime.fromisoformat(cfg.get("real_epoch", _EPOCH))
        agent_epoch = datetime.datetime.fromisoformat(cfg.get("agent_epoch", _EPOCH))
        ratio = float(cfg.get("ratio", "1.0"))
        if ratio <= 0:
            ratio = 1.0
        elapsed = (datetime.datetime.now(datetime.timezone.utc) - real_epoch).total_seconds()
        return agent_epoch + datetime.timedelta(seconds=elapsed * ratio)
    except Exception:
        return datetime.datetime.now(datetime.timezone.utc)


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


def _fmt(dt: datetime.datetime) -> str:
    return dt.isoformat(timespec="seconds")


def _job_summary(row) -> dict:
    return {
        "id": str(row["id"]),
        "name": str(row["name"] or ""),
        "message": str(row["message"] or ""),
        "interval_seconds": int(row["interval_seconds"] or 0),
        "next_run": str(row["next_run"] or ""),
        "last_run": str(row["last_run"] or "") if row["last_run"] else None,
        "run_count": int(row["run_count"] or 0),
        "enabled": bool(row["enabled"]),
    }


def _list_jobs(svc, agent_id: str, limit: int) -> list[dict]:
    rows = svc.query(
        "SELECT * FROM app_cron_jobs WHERE agent_id = ? "
        "ORDER BY next_run ASC LIMIT ?",
        (agent_id, limit),
    )
    return [_job_summary(r) for r in rows]


def _create_job(svc, agent_id: str, name: str, message: str, interval,
                enabled: bool, max_jobs: int) -> dict:
    seconds, err = _parse_interval(interval)
    if err:
        return {"success": False, "error": err, "action": "create"}
    name = (name or "").strip()[:_MAX_NAME] or "job"
    message = (message or "")[:_MAX_MESSAGE]

    count_row = svc.query_one(
        "SELECT COUNT(*) AS cnt FROM app_cron_jobs WHERE agent_id = ?", (agent_id,)
    )
    if int(count_row["cnt"] or 0) >= max_jobs:
        return {
            "success": False,
            "error": f"Job limit reached ({max_jobs}). Cancel a job first.",
            "action": "create",
        }

    now = _agent_now(svc)
    next_run = now + datetime.timedelta(seconds=seconds)
    job_id = uuid.uuid4().hex[:8]
    svc.execute(
        """INSERT INTO app_cron_jobs
           (id, agent_id, name, message, interval_seconds, next_run, last_run,
            run_count, enabled, created_at)
           VALUES (?, ?, ?, ?, ?, ?, NULL, 0, ?, ?)""",
        (job_id, agent_id, name, message, seconds, _fmt(next_run),
         int(bool(enabled)), now.isoformat()),
    )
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


def _cancel_job(svc, agent_id: str, job_id: str) -> dict:
    job_id = (job_id or "").strip()
    if not job_id:
        return {"success": False, "error": "job_id is required for cancel", "action": "cancel"}
    cur = svc.execute(
        "DELETE FROM app_cron_jobs WHERE id = ? AND agent_id = ?", (job_id, agent_id)
    )
    deleted = int(getattr(cur, "rowcount", 0) or 0)
    if not deleted:
        return {"success": False, "error": f"Job '{job_id}' not found", "action": "cancel"}
    return {
        "success": True,
        "action": "cancel",
        "agent_id": agent_id,
        "job_id": job_id,
        "past_action_summary": f"Cancelled cron job {job_id}",
    }


def _check_jobs(svc, agent_id: str, max_fires: int, max_wait: int) -> dict:
    now = _agent_now(svc)
    now_s = _fmt(now)
    due = svc.query(
        "SELECT * FROM app_cron_jobs WHERE agent_id = ? AND enabled = 1 "
        "AND next_run <= ? ORDER BY next_run ASC LIMIT ?",
        (agent_id, now_s, max_fires),
    )
    fired: list[dict] = []
    for row in due:
        interval = max(1, int(row["interval_seconds"] or 1))
        old_next = datetime.datetime.fromisoformat(str(row["next_run"]))
        if old_next.tzinfo is None:
            old_next = old_next.replace(tzinfo=datetime.timezone.utc)
        # Jump whole intervals so a long-idle job does not loop.
        steps = max(1, int(math.floor((now - old_next).total_seconds() / interval)) + 1)
        new_next = old_next + datetime.timedelta(seconds=steps * interval)
        svc.execute(
            "UPDATE app_cron_jobs SET next_run = ?, last_run = ?, "
            "run_count = run_count + 1 WHERE id = ? AND agent_id = ?",
            (_fmt(new_next), now_s, str(row["id"]), agent_id),
        )
        fired.append({
            "id": str(row["id"]),
            "name": str(row["name"] or ""),
            "message": str(row["message"] or ""),
            "fired_at": now_s,
            "next_run": _fmt(new_next),
            "run_count": int(row["run_count"] or 0) + 1,
        })

    remaining = svc.query(
        "SELECT next_run FROM app_cron_jobs WHERE agent_id = ? AND enabled = 1 "
        "ORDER BY next_run ASC LIMIT 1",
        (agent_id,),
    )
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
        "jobs": _list_jobs(svc, agent_id, _MAX_INTERFACE_LINES),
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


def execute_cron_job(svc, agent_id: str, params: dict, app_config: dict) -> dict:
    max_jobs = _clamp_int(app_config.get("max_jobs", _DEFAULT_MAX_JOBS), _DEFAULT_MAX_JOBS, 1, _MAX_MAX_JOBS)
    max_fires = _clamp_int(app_config.get("max_fires_per_check", _DEFAULT_MAX_FIRES), _DEFAULT_MAX_FIRES, 1, _MAX_MAX_FIRES)
    max_wait = _clamp_int(app_config.get("max_wait_seconds", _DEFAULT_MAX_WAIT), _DEFAULT_MAX_WAIT, 1, _MAX_MAX_WAIT)

    if not agent_id:
        return {"success": False, "error": "agent_id is required"}

    try:
        _ensure_table(svc)
    except Exception as e:
        return {"success": False, "error": f"Could not initialise job store: {e}"}

    action = str(params.get("action") or "list").lower()
    if action in ("create", "schedule"):
        return _create_job(
            svc, agent_id, params.get("name", ""), params.get("message", ""),
            params.get("interval", "5m"), bool(params.get("enabled", True)), max_jobs,
        )
    if action in ("cancel", "delete", "remove"):
        return _cancel_job(svc, agent_id, params.get("job_id", ""))
    if action in ("check", "tick", "run"):
        return _check_jobs(svc, agent_id, max_fires, max_wait)

    jobs = _list_jobs(svc, agent_id, _MAX_INTERFACE_LINES)
    return {
        "success": True,
        "action": "list",
        "agent_id": agent_id,
        "agent_time": _fmt(_agent_now(svc)),
        "jobs": jobs,
        "job_count": len(jobs),
        "past_action_summary": f"Listed {len(jobs)} cron job(s)",
    }


def generate_cron_job_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    lines = [app_header("cron_job", tab_label), status_open(), ""]

    if result is None:
        result = params.get("result") or params.get("last_result")

    fired = params.get("fired") or (result or {}).get("fired")
    if fired:
        f = fired[0] if isinstance(fired, list) else fired
        lines.append(f"  Fired: {f.get('name', '')} at {f.get('fired_at', '')}")
        if f.get("message"):
            lines.append(f"  Message: {f.get('message', '')}")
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
        for j in jobs:
            flag = "" if j.get("enabled") else " [disabled]"
            lines.append(
                f"  {j.get('id', '')} {j.get('name', '')}{flag} "
                f"every {j.get('interval_seconds', 0)}s"
            )
            lines.append(f"    next={j.get('next_run', '')} runs={j.get('run_count', 0)}")
    else:
        lines.append("  No recurring jobs. Create with "
                     '{"action": "create", "name": "...", "message": "...", "interval": "5m"}.')

    if result and result.get("success") and result.get("action") == "check":
        lines.append("")
        lines.append(f"  Last check: fired {result.get('fired_count', 0)}"
                     + (f", next in {result.get('next_run_in_seconds')}s"
                        if result.get("next_run_in_seconds") else ""))
    elif result and not result.get("success"):
        lines.append(error_line(result))
    elif result is None:
        lines.append(not_executed('Run execute with {"action": "list"|"create"|"check"|"cancel"}.'))

    if len(lines) > _MAX_INTERFACE_LINES:
        lines = lines[:_MAX_INTERFACE_LINES - 1] + [
            f"  ... ({len(lines) - _MAX_INTERFACE_LINES + 1} more lines truncated)"
        ]
    return join_lines(lines)


class CronJobHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_cron_job_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        svc = _get_svc(self.ctx)
        if svc is None:
            return {
                "success": False,
                "error": "Cron service unavailable (no agent-scoped DB handle in handler context)",
                "past_action_summary": "Cron job failed: no DB handle",
            }
        app_config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        result = execute_cron_job(svc, params.get("agent_id", ""), params, app_config)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label and result.get("success"):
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
