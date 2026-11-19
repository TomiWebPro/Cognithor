"""Per-agent tab-state append-only execution ledger for composed runs.

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
`start` a named run, `record` capped {step, app_id, status, summary, tab_ref}
entries (re-recording a step updates it in place for loop-control idempotence),
`finish` with an outcome, and `report`/`list` a compact ordered trace with a
failure list and counts. The runs registry is held in an explicit `runs_state`
param echoed to this tab via _update_tabs — the tab is the single source of
truth (issue #115), so no process-global dict is used. Read-only on other tabs,
no I/O, no execution, no secrets.
"""
from __future__ import annotations

import json
import re
import time
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "run_log"
_VALID_OPS = ("start", "record", "finish", "report", "list", "clear")
_VALID_RECORD_STATUS = frozenset({"ok", "fail", "skip"})
_VALID_OUTCOMES = frozenset({"ok", "fail", "partial"})
_RUN_STATUSES = ("running", "ok", "fail", "partial")
_DEFAULT_MAX_RUNS = 10
_HARD_MAX_RUNS = 30
_DEFAULT_MAX_STEPS = 40
_HARD_MAX_STEPS = 100
_DEFAULT_MAX_CHARS = 400
_HARD_MAX_CHARS = 2000
_DEFAULT_TIMEOUT = 10
_HARD_TIMEOUT = 30
_INTERFACE_LINES = 50
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _clean_str(value, max_chars: int = 200) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = _CONTROL_RE.sub(" ", text)
    text, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text.strip()


def _cap_field(value, max_chars: int):
    """Return (cleaned value, was_truncated)."""
    text = _clean_str(value, max_chars)
    try:
        was = len(str(value or "")) > max_chars
    except Exception:
        was = False
    return text, was


def _parse_runs(raw) -> dict:
    """Normalize a dict-or-JSON runs registry into bounded run records."""
    if isinstance(raw, str):
        if not raw.strip():
            return {}
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return {}
    else:
        parsed = raw
    if not isinstance(parsed, dict):
        return {}
    runs: dict = {}
    for key, rec in parsed.items():
        rid = _clean_str(key, 80)
        if not rid or not isinstance(rec, dict):
            continue
        goal = _clean_str(rec.get("goal"), _HARD_MAX_CHARS)
        recipe = _clean_str(rec.get("recipe"), 200)
        status = rec.get("status") if rec.get("status") in _RUN_STATUSES else "running"
        steps = []
        if isinstance(rec.get("steps"), list):
            for s in rec["steps"][:_HARD_MAX_STEPS]:
                if not isinstance(s, dict):
                    continue
                step = _clean_str(s.get("step"), 80)
                if not step:
                    continue
                s_status = s.get("status") if s.get("status") in _VALID_RECORD_STATUS else "ok"
                steps.append({
                    "step": step,
                    "app_id": _clean_str(s.get("app_id"), 80),
                    "status": s_status,
                    "summary": _clean_str(s.get("summary"), _HARD_MAX_CHARS),
                    "tab_ref": _clean_str(s.get("tab_ref"), 80),
                })
        runs[rid] = {"goal": goal, "recipe": recipe, "status": status, "steps": steps}
    return runs


def _counts(steps: list) -> tuple[int, int, int]:
    ok = sum(1 for s in steps if s.get("status") == "ok")
    fail = sum(1 for s in steps if s.get("status") == "fail")
    skip = sum(1 for s in steps if s.get("status") == "skip")
    return ok, fail, skip


def _render_trace(rid: str, run: dict, max_chars: int):
    """Render a compact ordered step->status->summary trace + failure block."""
    steps = run.get("steps", [])
    ok, fail, skip = _counts(steps)
    lines = [
        f"Run: {rid}  Status: {run.get('status', 'running')}  "
        f"Steps: {len(steps)} ({ok}/{fail}/{skip})"
    ]
    if run.get("goal"):
        lines.append(f"  Goal: {run['goal']}")
    if run.get("recipe"):
        lines.append(f"  Recipe: {run['recipe']}")
    for i, s in enumerate(steps, 1):
        lines.append(
            f"  {i}. [{s.get('status', 'ok')}] "
            f"{s.get('app_id') or '-'} — {s.get('summary', '')}"
        )
    fails = [s for s in steps if s.get("status") == "fail"]
    if fails:
        lines.append("  Failed:")
        for s in fails:
            lines.append(f"    - {s.get('step')}: {s.get('summary', '')}")
    out, was, _ = truncate_text("\n".join(lines), max_chars=max_chars, marker="...")
    return out, was


def execute_run_log(
    *,
    runs_state=None,
    op="report",
    run_id="",
    goal="",
    recipe="",
    step="",
    app_id="",
    status="ok",
    summary="",
    tab_ref="",
    outcome="ok",
    max_runs=_DEFAULT_MAX_RUNS,
    max_steps=_DEFAULT_MAX_STEPS,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=_DEFAULT_TIMEOUT,
    agent_id="",
) -> dict:
    max_runs = _clamp_int(max_runs, _DEFAULT_MAX_RUNS, 1, _HARD_MAX_RUNS)
    max_steps = _clamp_int(max_steps, _DEFAULT_MAX_STEPS, 1, _HARD_MAX_STEPS)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    op = op if op in _VALID_OPS else "report"
    rid = _clean_str(run_id, 80)
    agent_id = _clean_str(agent_id, 64)
    deadline = time.monotonic() + timeout_seconds
    truncated = False

    runs = _parse_runs(runs_state) if runs_state else {}
    out_status = ""
    out_steps: list = []
    out_runs: list = []
    report_text = ""

    def done(ok, err=""):
        ok_count, fail_count, skip_count = _counts(out_steps)
        failures = [
            {"step": s.get("step", ""), "app_id": s.get("app_id", ""), "summary": s.get("summary", "")}
            for s in out_steps if s.get("status") == "fail"
        ][:max_steps]
        if ok:
            summary_text = (
                f"run_log: {op} {rid} -> {out_status or '-'}, "
                f"steps={len(out_steps)} fails={fail_count}"
            )
        else:
            summary_text = f"run_log failed: {err}"
        return {
            "success": ok,
            "op": op,
            "run_id": rid,
            "status": out_status,
            "steps": out_steps[:max_steps],
            "step_count": len(out_steps),
            "ok_count": ok_count,
            "fail_count": fail_count,
            "skip_count": skip_count,
            "failures": failures,
            "report": report_text,
            "runs": out_runs[:max_runs],
            "truncated": truncated,
            "error": err,
            "agent_id": agent_id,
            "runs_state": runs,
            "past_action_summary": summary_text,
        }

    def sync_active():
        """Project the active run into the displayed fields."""
        nonlocal out_status, out_steps, report_text, truncated
        run = runs.get(rid)
        if not run:
            out_status, out_steps, report_text = "", [], ""
            return
        out_status = run.get("status", "running")
        out_steps = list(run.get("steps", []))
        report_text, was = _render_trace(rid, run, max_chars)
        if was:
            truncated = True

    if op == "clear":
        if rid:
            if rid not in runs:
                return done(False, f"Unknown run: {rid}.")
            runs.pop(rid, None)
        else:
            runs = {}
        return done(True)

    if op == "list":
        for key, run in runs.items():
            if time.monotonic() > deadline:
                truncated = True
                break
            out_runs.append({
                "run_id": key,
                "goal": _clean_str(run.get("goal"), max_chars),
                "status": run.get("status", "running"),
                "step_count": len(run.get("steps", [])),
            })
        if len(out_runs) > max_runs:
            out_runs = out_runs[:max_runs]
            truncated = True
        return done(True)

    # All remaining ops address a named run.
    if not rid:
        return done(False, f"op={op} requires a non-empty 'run_id'.")

    if op == "start":
        if rid in runs:
            return done(False, f"Run already exists: {rid}.")
        if len(runs) >= max_runs:
            for oldest in list(runs)[: max(1, max_runs // 4)]:
                runs.pop(oldest, None)
            truncated = True
        goal_text, goal_was = _cap_field(goal, max_chars)
        recipe_text, recipe_was = _cap_field(recipe, max_chars)
        truncated = truncated or goal_was or recipe_was
        runs[rid] = {
            "goal": goal_text,
            "recipe": recipe_text,
            "status": "running",
            "steps": [],
        }
        sync_active()
        return done(True)

    if rid not in runs:
        return done(False, f"Unknown run: {rid}.")

    if op == "record":
        label = _clean_str(step, 80)
        if not label:
            return done(False, "op=record requires a non-empty 'step'.")
        rec_status = _clean_str(status, 16).lower() or "ok"
        if rec_status not in _VALID_RECORD_STATUS:
            return done(False, "status must be one of ok|fail|skip.")
        if time.monotonic() > deadline:
            truncated = True
            return done(True)
        summary_text, summary_was = _cap_field(summary, max_chars)
        app_text = _clean_str(app_id, 80)
        ref_text = _clean_str(tab_ref, 80)
        truncated = truncated or summary_was
        row = {
            "step": label,
            "app_id": app_text,
            "status": rec_status,
            "summary": summary_text,
            "tab_ref": ref_text,
        }
        steps = runs[rid]["steps"]
        updated = False
        for i, existing in enumerate(steps):
            if existing.get("step") == label:
                steps[i] = row  # idempotent retry of the same step id
                updated = True
                break
        if not updated:
            while len(steps) >= max_steps:
                steps.pop(0)  # bounded ledger: evict oldest, flag truncation
                truncated = True
            steps.append(row)
        sync_active()
        return done(True)

    if op == "finish":
        result = _clean_str(outcome, 16).lower() or "ok"
        if result not in _VALID_OUTCOMES:
            return done(False, "outcome must be one of ok|fail|partial.")
        runs[rid]["status"] = result
        sync_active()
        return done(True)

    # op == "report" — read-only projection of the active run.
    sync_active()
    return done(True)


def generate_run_log_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")
    res = result if isinstance(result, dict) else {}
    agent = _clean_str(params.get("agent_id") or res.get("agent_id"), 64)
    request_lines = []
    if agent:
        request_lines.append(f"  Agent: {agent}")
    if params.get("op") or res.get("op"):
        request_lines.append(f"  Op: {_clean_str(params.get('op') or res.get('op'), 32)}")
    if params.get("run_id") or res.get("run_id"):
        request_lines.append(f"  Run: {_clean_str(params.get('run_id') or res.get('run_id'), 80)}")

    def success_lines(r: dict):
        steps = r.get("steps") if isinstance(r.get("steps"), list) else []
        lines = [
            f"  Run: {_clean_str(r.get('run_id'), 80) or '-'}  "
            f"Status: {_clean_str(r.get('status'), 16) or '-'}  "
            f"Steps: {len(steps)} "
            f"({r.get('ok_count', 0)}/{r.get('fail_count', 0)}/{r.get('skip_count', 0)})"
        ]
        if r.get("op") == "list" and isinstance(r.get("runs"), list):
            for row in r["runs"][:12]:
                if not isinstance(row, dict):
                    continue
                lines.append(
                    f"  - {_clean_str(row.get('run_id'), 40)}: "
                    f"{_clean_str(row.get('status'), 12)} "
                    f"steps={row.get('step_count', 0)} "
                    f"goal={_clean_str(row.get('goal'), 48)}"
                )
        else:
            for i, s in enumerate(steps[:20], 1):
                if not isinstance(s, dict):
                    continue
                lines.append(
                    f"  {i:>2}. [{_clean_str(s.get('status'), 8)}] "
                    f"{_clean_str(s.get('app_id'), 40) or '-'} — "
                    f"{_clean_str(s.get('summary'), 120)}"
                )
            fails = [s for s in steps if isinstance(s, dict) and s.get("status") == "fail"]
            if fails:
                lines.append("  Failed:")
                for s in fails[:8]:
                    lines.append(
                        f"    - {_clean_str(s.get('step'), 40)}: "
                        f"{_clean_str(s.get('summary'), 120)}"
                    )
        if r.get("error"):
            lines.append(f"  Error: {r['error']}")
        if r.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        _APP_ID,
        tab_label,
        request_lines,
        res if res else None,
        success_lines,
        'Not executed yet. Run execute with {"op": "start", "run_id": "r1", "goal": "..."}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class RunLogHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_run_log_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        if not config and agent_id and ctx is not None:
            try:
                config = ctx.get_app_config(agent_id, _APP_ID) or {}
            except Exception:
                config = {}

        # Canonical state: explicit param first, else read it back from this
        # app's own open tab (tabs are the source of truth — no module global).
        state = params.get("runs_state")
        if state is None:
            state = params.get("runs")
        if not isinstance(state, (dict, str)):
            state = None
            tab = _read_state_tab(ctx, agent_id, tab_label or "")
            if tab is not None:
                candidate = tab["params"].get("runs_state")
                if isinstance(candidate, (dict, str)):
                    state = candidate
        result = execute_run_log(
            runs_state=state,
            op=params.get("op", "report") or "report",
            run_id=params.get("run_id", "") or "",
            goal=params.get("goal", "") or "",
            recipe=params.get("recipe", "") or "",
            step=params.get("step", "") or "",
            app_id=params.get("app_id", "") or "",
            status=params.get("status", "ok") or "ok",
            summary=params.get("summary", "") or "",
            tab_ref=params.get("tab_ref", "") or "",
            outcome=params.get("outcome", "ok") or "ok",
            max_runs=params.get("max_runs", config.get("max_runs", _DEFAULT_MAX_RUNS)),
            max_steps=params.get("max_steps", config.get("max_steps", _DEFAULT_MAX_STEPS)),
            max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=agent_id,
        )
        if tab_label and result.get("success"):
            stored = {
                k: v for k, v in result.items()
                if not k.startswith("_") and k != "runs_state"
            }
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "result": stored,
                    "runs_state": result.get("runs_state", {}),
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or f"run_log: {result.get('op', 'report')}"
        return f"run_log failed: {result.get('error', 'unknown error')}"


def _field(rec, name: str, default=None):
    if isinstance(rec, dict):
        return rec.get(name, default)
    try:
        if name in rec.keys():
            return rec[name]
    except Exception:
        pass
    return getattr(rec, name, default)


def _normalise_tab(rec, max_chars: int = 200) -> dict:
    params = {}
    raw_params = _field(rec, "params")
    if raw_params:
        try:
            params = json.loads(raw_params) or {}
        except (ValueError, TypeError):
            params = {}
    if not isinstance(params, dict):
        params = {}
    return {
        "app_id": _clean_str(_field(rec, "app_id"), 64),
        "tab_label": _clean_str(_field(rec, "tab_label"), 80) or None,
        "params": params,
    }


def _read_state_tab(ctx, agent_id: str, tab_label: str, max_tabs: int = 40) -> Optional[dict]:
    """Read this app's own tab params by app_id (+ label), read-only.

    Querying with an app_id filter avoids the generic 40-tab read cutoff that
    hides late-opened tabs when an agent has a large tab set.
    """
    if not agent_id or ctx is None:
        return None
    mgr = getattr(ctx, "_agent_app_mgr", None)
    records = []
    query = getattr(getattr(mgr, "_svc", None), "query", None)
    if callable(query):
        try:
            records = query(
                "SELECT app_id, tab_label, params FROM agent_open_apps "
                "WHERE agent_id = ? AND app_id = ? ORDER BY opened_at DESC LIMIT ?",
                (agent_id, _APP_ID, max_tabs),
            ) or []
        except Exception:
            records = []
    if not records:
        finder = getattr(mgr, "list_open_apps", None)
        if callable(finder):
            try:
                records = [
                    r for r in (finder(agent_id) or [])
                    if _clean_str(_field(r, "app_id"), 64) == _APP_ID
                ]
            except Exception:
                records = []
    for rec in records:
        if tab_label and _clean_str(_field(rec, "tab_label"), 80) != tab_label:
            continue
        return _normalise_tab(rec)
    return None
