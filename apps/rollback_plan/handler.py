"""Deterministic, read-only compensation planner for composed runs.

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
Given a capped step list (workflow/plan_validate convention), an optional
effect_audit-shaped report and an optional undo_table override, build the
reverse-order undo plan from a fail_at step back to the start. Each undo is
classified none/restore/inverse/manual — a missing inverse is NEVER invented;
it becomes a `manual` step with a clear reason. Emits manual_steps, auto_count,
the point_of_no_return, reversible/ready flags and ready-to-paste run_checkpoint
/ branch_gate / handoff_card params. The last plan is echoed into this app's own
tab via `_update_tabs` (tab-authoritative). No I/O, no execution, no mutation of
another tab.
"""
from __future__ import annotations

import json
import re
import time
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_text, truncate_lines
from core.app.app_manager import AppHandler

_DEFAULT_MAX_STEPS = 30
_HARD_MAX_STEPS = 60
_DEFAULT_MAX_ROWS = 30
_HARD_MAX_ROWS = 60
_DEFAULT_MAX_CHARS = 240
_HARD_MAX_CHARS = 1000
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_INTERFACE_LINES = 50
_VALID_OPS = ("plan", "clear")
_VALID_EFFECTS = ("read_only", "guarded_write", "external_effect", "irreversible")
_VALID_KINDS = ("none", "restore", "inverse", "manual")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# Minimal built-in effect table (used only when no effect_audit report is given).
_BUILTIN_EFFECT = {
    "notify.send": "external_effect", "notify.flush": "external_effect",
    "http_api.call": "external_effect", "agent_mail.send": "external_effect",
    "agent_chat.send": "external_effect", "cron_job.add": "external_effect",
    "reminder.set": "external_effect",
    "git.commit": "irreversible", "write_to_file": "irreversible",
    "edit_file": "irreversible", "patch_apply.apply": "irreversible",
    "patch_apply": "irreversible", "terminal.run": "irreversible",
}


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


def _json_line(obj, max_chars: int) -> str:
    try:
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        text = str(obj)
    text, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text


def _parse_steps(raw):
    if isinstance(raw, list):
        return list(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return list(parsed) if isinstance(parsed, list) else None
    if raw is None or raw == "" or raw == []:
        return []
    return None


def _parse_obj(raw):
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return dict(parsed) if isinstance(parsed, dict) else None
    return {}


def _effect_map(report) -> tuple[dict, str]:
    """Return (label -> effect, point_of_no_return) from an effect_audit report."""
    parsed = _parse_obj(report)
    if not isinstance(parsed, dict):
        return {}, ""
    effects = {}
    for row in parsed.get("rows") or []:
        if not isinstance(row, dict):
            continue
        label = _clean_str(row.get("label") or row.get("step"), 80)
        eff = _clean_str(row.get("effect"), 32)
        if label and eff in _VALID_EFFECTS:
            effects[label] = eff
    point = _clean_str(parsed.get("point_of_no_return"), 80)
    return effects, point


def _undo_spec(raw_table):
    """Normalize an undo_table into {(app.op|app): kind} or None when invalid."""
    parsed = _parse_obj(raw_table)
    if not isinstance(parsed, dict):
        return None
    out = {}
    for key, value in parsed.items():
        k = _clean_str(key, 80).lower()
        if not k:
            continue
        v = _clean_str(value, 80).lower()
        if v in ("manual", "restore", "inverse", "none"):
            out[k] = v
        elif v:
            # A plain undo op string -> manual with that op noted.
            out[k] = "manual"
    return out


def execute_rollback_plan(
    *,
    steps=None,
    effect_report=None,
    undo_table=None,
    fail_at="",
    op="plan",
    max_steps=_DEFAULT_MAX_STEPS,
    max_rows=_DEFAULT_MAX_ROWS,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=_DEFAULT_TIMEOUT,
    agent_id="",
) -> dict:
    max_steps = _clamp_int(max_steps, _DEFAULT_MAX_STEPS, 1, _HARD_MAX_STEPS)
    max_rows = _clamp_int(max_rows, _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    op = op if op in _VALID_OPS else "plan"
    fail_at = _clean_str(fail_at, 80)
    agent_id = _clean_str(agent_id, 64)
    truncated = False
    deadline = time.monotonic() + timeout_seconds

    def done(ok, err="", *, step_count=0, rows=None, manual=None, auto=0, point="",
             reversible=False, ready=False, plan="", gate="", focus=""):
        return {
            "success": ok,
            "op": op,
            "step_count": step_count,
            "rows": rows or [],
            "manual_steps": manual or [],
            "auto_count": auto,
            "point_of_no_return": point,
            "reversible": reversible,
            "ready": ready,
            "plan_params": plan,
            "gate_params": gate,
            "focus_hint": focus,
            "truncated": truncated,
            "error": err,
            "agent_id": agent_id,
            "past_action_summary": (
                f"rollback_plan: {op} -> steps={step_count} undo={len(rows or [])} "
                f"auto={auto} manual={len(manual or [])} reversible={reversible}"
            ) if ok else f"rollback_plan failed: {err}",
        }

    if op not in _VALID_OPS:
        return done(False, f"Invalid op: {op!r}. Use plan|clear.")
    if op == "clear":
        return done(True)

    raw = _parse_steps(steps)
    if raw is None:
        return done(False, "steps must be a list or a JSON string of a list.")
    if not raw:
        return done(False, "No steps to plan for (empty 'steps').")

    parsed_table = _undo_spec(undo_table)
    if parsed_table is None:
        return done(False, "undo_table must be a JSON object of app/op -> kind.")

    effect_map, report_point = _effect_map(effect_report)

    if len(raw) > max_steps:
        raw = raw[:max_steps]
        truncated = True

    # Normalize steps and find the fail index.
    norm = []
    seen = set()
    for index, step in enumerate(raw):
        if not isinstance(step, dict):
            truncated = True
            continue
        label = _clean_str(step.get("label") or step.get("step") or f"step{index + 1}", 80) or f"step{index + 1}"
        if label in seen:
            return done(False, f"Duplicate step label: {label}.")
        seen.add(label)
        app_id = _clean_str(step.get("app_id"), 64)
        step_op = _clean_str(step.get("op"), 64)
        params = step.get("params") if isinstance(step.get("params"), dict) else {}
        norm.append({
            "label": label,
            "app_id": app_id,
            "op": step_op,
            "params": params,
        })
    if not norm:
        return done(False, "No usable steps after validation.")

    fail_label = fail_at or report_point or norm[-1]["label"]
    fail_index = next((i for i, s in enumerate(norm) if s["label"] == fail_label), None)
    if fail_index is None:
        return done(False, f"Unknown fail_at step: {fail_label}.")

    point = report_point or ""
    before = list(reversed(norm[:fail_index]))
    if len(before) > max_rows:
        before = before[:max_rows]
        truncated = True

    rows = []
    manual = []
    auto = 0
    for step in before:
        if time.monotonic() > deadline:
            truncated = True
            break
        app_id, step_op, label = step["app_id"], step["op"], step["label"]
        params = step["params"]
        key = f"{app_id}.{step_op}" if step_op else app_id
        effect = effect_map.get(label) or _BUILTIN_EFFECT.get(key) or _BUILTIN_EFFECT.get(app_id) or "read_only"
        if effect not in _VALID_EFFECTS:
            effect = "read_only"

        kind = ""
        for candidate in (parsed_table.get(key), parsed_table.get(app_id)):
            if candidate:
                kind = candidate
                break
        undo_params = {}
        reason = ""
        if not kind and app_id == "write_to_file" and "prior" in params:
            kind = "restore"
            undo_params = {
                "app_id": "write_to_file",
                "params": {"path": params.get("path", ""), "content": params.get("prior", "")},
            }
            reason = "restore prior file content"
        if not kind and app_id == "patch_apply" and step_op in ("apply", "") and "undo" in params:
            kind = "inverse"
            undo_params = {
                "app_id": "patch_apply",
                "params": {"diff": params.get("undo", ""), "dry_run": True, "confirm": False},
            }
            reason = "apply inverse diff (dry-run first)"
        if not kind and effect in ("external_effect", "irreversible"):
            kind = "manual"
            reason = "no automated inverse - undo by hand"
        if not kind:
            kind = "none"
            reason = "no state to unwind"

        # An overridden 'restore'/'inverse' without concrete params still gets a
        # ready-to-paste sketch (never a fabricated app-op that does not exist).
        if kind == "restore" and not undo_params:
            undo_params = {"app_id": "write_to_file", "params": {"path": params.get("path", ""), "content": params.get("prior", "")}}
            reason = reason or "restore prior file content (override)"
        if kind == "inverse" and not undo_params:
            undo_params = {"app_id": "patch_apply", "params": {"diff": params.get("undo", ""), "dry_run": True, "confirm": False}}
            reason = reason or "apply inverse diff (override, dry-run first)"
        if kind in ("manual", "none") and not reason:
            reason = "no automated inverse - undo by hand" if kind == "manual" else "no state to unwind"

        row = {
            "step": label,
            "app_id": app_id,
            "effect": effect,
            "undo_kind": kind,
            "undo_params": undo_params,
            "reason": _clean_str(reason, max_chars),
        }
        rows.append(row)
        if kind == "manual":
            manual.append(label)
        if kind in ("restore", "inverse"):
            auto += 1

    if len(rows) > max_rows:
        rows = rows[:max_rows]
        truncated = True
    if len(manual) > max_rows:
        manual = manual[:max_rows]
        truncated = True

    reversible = not manual
    ready = bool(rows) and reversible and auto > 0

    undo_steps = []
    for row in rows:
        if row["undo_kind"] in ("restore", "inverse") and row["undo_params"]:
            undo_steps.append({
                "app_id": row["undo_params"].get("app_id", ""),
                "params": row["undo_params"].get("params", {}),
            })
    plan = {"op": "save", "name": "rollback_undo", "steps": undo_steps[:max_rows]}

    if manual:
        gate = {
            "op": "set",
            "name": "rollback_gate",
            "conditions": [{"field": "manual_steps_cleared", "op": "eq", "value": True}],
            "branches": {
                "continue": {"app_id": "run_checkpoint", "params": {"op": "resume", "name": "rollback_undo"}},
                "halt": {"app_id": "notes", "params": {"content": "Manual undo steps remain - do not continue"}},
            },
            "default_branch": "halt",
        }
    else:
        gate = {
            "op": "set",
            "name": "rollback_gate",
            "conditions": [{"field": "ready", "op": "eq", "value": True}],
            "branches": {
                "continue": {"app_id": "run_checkpoint", "params": {"op": "resume", "name": "rollback_undo"}},
                "halt": {"app_id": "notes", "params": {"content": "Nothing safe to auto-unwind"}},
            },
            "default_branch": "halt",
        }

    first_manual = next((r for r in rows if r["undo_kind"] == "manual"), None)
    if first_manual:
        focus = {
            "op": "set",
            "name": f"manual_undo_{first_manual['step']}",
            "value": {
                "step": first_manual["step"],
                "app_id": first_manual["app_id"],
                "effect": first_manual["effect"],
                "reason": first_manual["reason"],
            },
        }
    elif rows and auto == 0:
        focus = {"op": "read", "note": "nothing to unwind - all steps read-only"}
    else:
        focus = {}

    return done(
        True,
        step_count=len(norm),
        rows=rows,
        manual=manual,
        auto=auto,
        point=point,
        reversible=reversible,
        ready=ready,
        plan=_json_line(plan, max_chars * 6),
        gate=_json_line(gate, max_chars * 6),
        focus=_json_line(focus, max_chars * 3) if focus else "",
    )


def generate_rollback_plan_interface(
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
        request_lines.append(f"  Op: {_clean_str(params.get('op') or res.get('op'), 24)}")
    if params.get("fail_at"):
        request_lines.append(f"  Fail at: {_clean_str(params.get('fail_at'), 80)}")

    def success_lines(r: dict):
        lines = [
            f"  Steps: {r.get('step_count', 0)}  Undo: {len(r.get('rows', []))}  "
            f"Auto: {r.get('auto_count', 0)}  Manual: {len(r.get('manual_steps', []))}  "
            f"Reversible: {'yes' if r.get('reversible') else 'no'}  "
            f"Ready: {'yes' if r.get('ready') else 'no'}",
        ]
        if r.get("point_of_no_return"):
            lines.append(f"  Point of no return: {r['point_of_no_return']}")
        for row in r.get("rows", [])[:30]:
            if not isinstance(row, dict):
                continue
            mark = ""
            if row.get("undo_params"):
                mark = f" -> {_json_line(row['undo_params'], 200)}"
            lines.append(
                f"  {row.get('undo_kind', '?')} {row.get('step', '?')} "
                f"({row.get('app_id') or '-'}) - {row.get('reason', '')}{mark}"
            )
        if r.get("manual_steps"):
            lines.append(f"  Manual: {', '.join(str(x) for x in r['manual_steps'])}")
        if r.get("plan_params"):
            lines.append(f"  Next (run_checkpoint.save): {r['plan_params']}")
        if r.get("gate_params"):
            lines.append(f"  Next (branch_gate.set): {r['gate_params']}")
        if r.get("focus_hint"):
            lines.append(f"  Focus: {r['focus_hint']}")
        if r.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "rollback_plan",
        tab_label,
        request_lines,
        res if res else None,
        success_lines,
        'Not executed yet. Run execute with {"op":"plan","steps":[{label,app_id,op,params?}],"fail_at":"..."}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class RollbackPlanHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_rollback_plan_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        if not config and agent_id and ctx is not None:
            try:
                config = ctx.get_app_config(agent_id, "rollback_plan") or {}
            except Exception:
                config = {}

        result = execute_rollback_plan(
            steps=params.get("steps"),
            effect_report=params.get("effect_report", {}),
            undo_table=params.get("undo_table", {}),
            fail_at=params.get("fail_at", "") or "",
            op=params.get("op", "plan") or "plan",
            max_steps=params.get("max_steps", config.get("max_steps", _DEFAULT_MAX_STEPS)),
            max_rows=params.get("max_rows", config.get("max_rows", _DEFAULT_MAX_ROWS)),
            max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=agent_id,
        )
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [{
                "app_id": "rollback_plan",
                "tab_label": tab_label,
                "params": {"result": stored, "agent_id": agent_id},
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "rollback_plan ran"
        return f"rollback_plan failed: {result.get('error', 'unknown error')}"
