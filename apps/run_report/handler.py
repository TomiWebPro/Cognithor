"""Deterministic offline run-retrospective assembler for composed runs.

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
`build` joins a goal + criteria (goal_gate / goal_decompose shape), a run_log
trace, step_check rows, gate flags, named values and cost signals into a compact
human-readable report with an outcome verdict (delivered/partial/failed/unknown),
done/trustworthy/score flags, residual gaps and ready-to-paste recipe_capture /
task_board / notify / answer_draft handoffs. `set`/`list`/`get`/`clear` manage
named reports.

Reports live in this app's own tab via ``_update_tabs`` — the tab is the single
source of truth (issue #115), so no process-global dict is used. ``state_json``
is an explicit seed/transplant for self-tab read-back (the branch_merge pattern).
It only joins supplied data and emits params — it never opens, runs or mutates
another tab; no network/filesystem/shell I/O. Absence of evidence is never a
fabricated pass; unmet criteria and red flags stay visible as residual gaps.
"""
from __future__ import annotations

import json
import re
import time
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_text, truncate_lines
from core.app.app_manager import AppHandler

_DEFAULT_MAX_LINES = 24
_HARD_MAX_LINES = 60
_DEFAULT_MAX_CHARS = 200
_HARD_MAX_CHARS = 500
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_INTERFACE_LINES = 50
_VALID_OPS = ("build", "set", "list", "get", "clear")
_PASS_STATUSES = {"ok", "done", "passed", "success"}
_FAIL_STATUSES = {"fail", "failed", "error", "red"}
_RED_FLAGS = {"red", "denied", "fail", "failed", "block", "blocked", "false"}
_GREEN_FLAGS = {"green", "ok", "pass", "passed", "true", "allow", "allowed"}
_RESEARCH_RE = re.compile(r"compare|explain|what|why|how|source|evidence|research|summari[sz]e", re.I)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_COST_KEYS = ("fetches", "retries", "wait_seconds", "tabs", "spend")


# --------------------------------------------------------------------------- #
# small helpers (shared shape with sibling offline compose apps)
# --------------------------------------------------------------------------- #
def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _parse_int(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _parse_num(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f


def _to_bool(value, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "1", "yes", "on"):
            return True
        if low in ("false", "0", "no", "off"):
            return False
    return default


def _clean_str(value, max_chars: int = 200, flags: Optional[dict] = None) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = _CONTROL_RE.sub(" ", text)
    text, was, _ = truncate_text(text, max_chars=max_chars, marker="...")
    if was and isinstance(flags, dict):
        flags["truncated"] = True
    return text.strip()


def _json_line(obj, max_chars: int, flags: Optional[dict] = None) -> str:
    try:
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        text = str(obj)
    text, was, _ = truncate_text(text, max_chars=max_chars, marker="...")
    if was and isinstance(flags, dict):
        flags["truncated"] = True
    return text


def _parse_value(raw):
    """Return native value for a param (dict/list/native or JSON string), else None."""
    if isinstance(raw, (dict, list)):
        return raw
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return None
        try:
            return json.loads(s)
        except (ValueError, TypeError):
            return s if s[0] not in "[{" else None
    return None


def _as_dict(raw):
    val = _parse_value(raw)
    if val is None or val == "" or val == [] or val == {}:
        return {}
    return val if isinstance(val, dict) else None


def _empty(value) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _bad_json(raw) -> bool:
    """True for a string that looks like JSON but does not parse (clean error path)."""
    if not isinstance(raw, str):
        return False
    s = raw.strip()
    if not s or s[0] not in "[{":
        return False
    try:
        json.loads(s)
        return False
    except (ValueError, TypeError):
        return True


# --------------------------------------------------------------------------- #
# state (tab-authoritative; state_json is an explicit seed/transplant)
# --------------------------------------------------------------------------- #
def _seed_state(value) -> dict:
    empty = {"reports": {}, "current": "", "last": None}
    if isinstance(value, str):
        if not value.strip():
            return empty
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return empty
    if not isinstance(value, dict):
        return empty
    raw = value.get("reports")
    current = _clean_str(value.get("current"), 80)
    if not isinstance(raw, dict):
        raw = {}
    reports = {}
    for name, rep in list(raw.items())[:_HARD_MAX_LINES]:
        key = _clean_str(name, 80)
        if not key or not isinstance(rep, dict):
            continue
        reports[key] = rep
    if current not in reports:
        current = next(iter(reports), "")
    last = value.get("last")
    return {"reports": reports, "current": current,
            "last": last if isinstance(last, dict) else None}


def _state_str(state: dict) -> str:
    return _json_line(state, 20000)


# --------------------------------------------------------------------------- #
# decoding (deterministic; absence is never a guessed pass)
# --------------------------------------------------------------------------- #
def _decode_goal(raw, max_chars: int, flags: dict):
    """Return (text, criteria rows, goal_done, goal_score)."""
    val = _parse_value(raw)
    if isinstance(val, str) or (val is not None and not isinstance(val, dict)):
        return _clean_str(val, max_chars, flags), [], None, None
    root = val if isinstance(val, dict) else {}
    # goal_gate shape: {goal: {text, criteria, done, score}}
    obj = root.get("goal") if isinstance(root.get("goal"), dict) else root
    text = _clean_str(obj.get("text") or obj.get("title") or root.get("text"), max_chars, flags)
    done = obj.get("done", root.get("done"))
    score = _parse_num(obj.get("score", root.get("score")))
    raw_criteria = obj.get("criteria", root.get("criteria"))
    criteria = []
    if isinstance(raw_criteria, dict):
        raw_criteria = [dict(v, id=k) if isinstance(v, dict) else {"id": k, "met": v}
                        for k, v in raw_criteria.items()]
    if isinstance(raw_criteria, list):
        for rec in raw_criteria[:_HARD_MAX_LINES]:
            if isinstance(rec, str):
                rec = {"id": rec}
            if not isinstance(rec, dict):
                continue
            cid = _clean_str(rec.get("id") or rec.get("name"), 80, flags)
            if not cid:
                continue
            has_met = "met" in rec
            met = _to_bool(rec.get("met"), False) if has_met else False
            known = has_met or "passed" in rec or "status" in rec
            if not known and rec.get("condition") in (None, ""):
                status = "unknown"
            elif has_met:
                status = "met" if met else "unmet"
            else:
                status = _clean_str(rec.get("status"), 16, flags).lower() or "unknown"
                if status in _PASS_STATUSES:
                    status = "met"
                elif status in _FAIL_STATUSES or status in ("unmet",):
                    status = "unmet"
                else:
                    status = "unknown"
            criteria.append({"id": cid, "status": status,
                             "reason": _clean_str(rec.get("reason"), max_chars, flags)})
    return text, criteria, (done if isinstance(done, bool) else None), score


def _decode_steps(raw_run, raw_checks, max_chars: int, flags: dict):
    """Return (steps, counts) where each step has label/status/summary."""
    run_val = _parse_value(raw_run)
    if isinstance(run_val, dict):
        raw_steps = run_val.get("steps")
        if raw_steps is None:
            raw_steps = run_val.get("results")
    elif isinstance(run_val, list):
        raw_steps = run_val
    else:
        raw_steps = None
    if not isinstance(raw_steps, list):
        raw_steps = []

    steps = []
    for rec in raw_steps[:_HARD_MAX_LINES]:
        if isinstance(rec, str):
            rec = {"step": rec}
        if not isinstance(rec, dict):
            continue
        label = _clean_str(rec.get("step") or rec.get("label") or rec.get("name"), 80, flags)
        if not label:
            continue
        status = _clean_str(rec.get("status"), 24, flags).lower() or "pending"
        steps.append({"label": label, "status": status,
                      "summary": _clean_str(rec.get("summary"), max_chars, flags)})

    # step_check rows refine a matching label's status.
    checks = _parse_value(raw_checks)
    if isinstance(checks, dict):
        checks = checks.get("checks") or checks.get("rows")
    if isinstance(checks, list):
        by_label = {}
        for rec in checks[:_HARD_MAX_LINES]:
            if not isinstance(rec, dict):
                continue
            label = _clean_str(rec.get("label") or rec.get("step"), 80, flags)
            if not label:
                continue
            if "passed" in rec:
                by_label[label] = "ok" if _to_bool(rec["passed"], False) else "failed"
            elif "status" in rec:
                by_label[label] = _clean_str(rec.get("status"), 24, flags).lower()
        for step in steps:
            if step["label"] in by_label:
                step["status"] = by_label[step["label"]]

    counts = {"ok": 0, "failed": 0, "pending": 0, "total": len(steps)}
    for step in steps:
        if step["status"] in _PASS_STATUSES:
            counts["ok"] += 1
        elif step["status"] in _FAIL_STATUSES:
            counts["failed"] += 1
        else:
            counts["pending"] += 1
    return steps, counts


def _decode_flags(raw, max_chars: int, flags: dict):
    """Return (rows, no_red, any_red). Absent flags are unknown, never green."""
    val = _parse_value(raw)
    if val is None or val == "":
        return [], True, False
    if isinstance(val, dict) and isinstance(val.get("flags"), list):
        raw_flags = val.get("flags")
    elif isinstance(val, list):
        raw_flags = val
    elif isinstance(val, dict):
        raw_flags = [{"name": k, "status": v} for k, v in val.items()]
    else:
        return [], True, False
    rows = []
    any_red = False
    for rec in raw_flags[:_HARD_MAX_LINES]:
        if isinstance(rec, str):
            rec = {"name": rec}
        if not isinstance(rec, dict):
            continue
        name = _clean_str(rec.get("name") or rec.get("flag"), 80, flags)
        if not name:
            continue
        raw_status = rec.get("status", rec.get("value"))
        low = str(raw_status).strip().lower() if raw_status is not None else ""
        if low in _RED_FLAGS or raw_status is False:
            status = "red"
            any_red = True
        elif low in _GREEN_FLAGS or raw_status is True:
            status = "green"
        elif isinstance(rec.get("ok"), bool):
            status = "green" if rec["ok"] else "red"
            any_red = any_red or not rec["ok"]
        else:
            status = "unknown"
        rows.append({"name": name, "status": status})
    return rows, not any_red, any_red


def _decode_costs(raw, flags: dict):
    val = _parse_value(raw)
    if not isinstance(val, dict):
        return {}, None
    out = {}
    for key in _COST_KEYS:
        if key in val:
            num = _parse_num(val[key])
            if num is not None:
                out[key] = int(num) if num.is_integer() else num
    budget = _parse_num(val.get("budget"))
    if budget is not None:
        out["budget"] = int(budget) if budget.is_integer() else budget
    return out, budget


def _drift_reported(run_val, flags_rows) -> bool:
    """A supplied drifted/plan-drift signal makes a run untrustworthy."""
    if isinstance(run_val, dict):
        for key in ("drifted", "plan_drifted"):
            if run_val.get(key) is True:
                return True
        drift = run_val.get("plan_drift") or run_val.get("drift")
        if isinstance(drift, dict) and drift.get("drifted") is True:
            return True
    for row in flags_rows:
        if "drift" in row["name"].lower() and row["status"] == "red":
            return True
    return False


# --------------------------------------------------------------------------- #
# core assembly
# --------------------------------------------------------------------------- #
def execute_build(
    *,
    state_json=None,
    op="build",
    goal=None,
    run=None,
    steps=None,
    flags=None,
    values=None,
    costs=None,
    name="",
    report_json=None,
    max_lines=_DEFAULT_MAX_LINES,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=_DEFAULT_TIMEOUT,
    agent_id="",
) -> dict:
    flags_state = {"truncated": False}
    agent_id = _clean_str(agent_id, 64, flags_state)
    state = (_seed_state(state_json) if not _empty(state_json)
             else {"reports": {}, "current": "", "last": None})
    name = _clean_str(name, 80, flags_state)
    if op not in _VALID_OPS:
        return _done(op, name, False, f"Invalid op {op!r}; expected one of {list(_VALID_OPS)}.",
                     state, flags_state, agent_id)

    for key, value, default in (
        ("max_lines", max_lines, _DEFAULT_MAX_LINES),
        ("max_chars", max_chars, _DEFAULT_MAX_CHARS),
        ("timeout_seconds", timeout_seconds, _DEFAULT_TIMEOUT),
    ):
        if _parse_int(value) is None:
            return _done(op, name, False, f"{key} must be an integer.",
                         state, flags_state, agent_id)
    max_lines = _clamp_int(max_lines, _DEFAULT_MAX_LINES, 5, _HARD_MAX_LINES)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    deadline = time.monotonic() + timeout_seconds

    # A string that looks like JSON but does not parse is a clean error, never an
    # empty/missing value (absence must not be read as a pass).
    if op == "build":
        for label, raw in (("goal_json", goal), ("run_json", run), ("steps_json", steps),
                           ("flags_json", flags), ("values_json", values), ("costs_json", costs)):
            if _bad_json(raw):
                return _done(op, name, False, f"{label} is malformed JSON.",
                             state, flags_state, agent_id)

    if op == "clear":
        state = {"reports": {}, "current": "", "last": None}
        return _done(op, name, True, "", state, flags_state, agent_id,
                     extra={"report": "Cleared all run_report entries."})
    if op == "list":
        rows = []
        for key, rep in state["reports"].items():
            rows.append({"label": key, "outcome": rep.get("outcome", "?")})
            if len(rows) >= max_lines:
                flags_state["truncated"] = True
                break
        summary = f"{len(state['reports'])} report(s) stored; current={state.get('current') or '-'}."
        return _done(op, name, True, "", state, flags_state, agent_id,
                     extra={"report": _clean_str(summary, max_chars, flags_state), "rows": rows})
    if op == "get":
        key = name or state.get("current") or ""
        rep = state["reports"].get(key)
        if rep is None:
            return _done(op, name, False, f"No stored report {key!r}; use op=set first.",
                         state, flags_state, agent_id)
        return _done(op, name, True, "", state, flags_state, agent_id,
                     extra={k: rep.get(k) for k in _REPORT_KEYS})
    if op == "set":
        rep = _parse_value(report_json)
        if rep is None:
            rep = _parse_value(goal) if isinstance(_parse_value(goal), dict) else None
        if not isinstance(rep, dict):
            return _done(op, name, False, "report_json must be a JSON object.",
                         state, flags_state, agent_id)
        key = name or _clean_str(rep.get("name"), 80, flags_state) or "current"
        state["reports"][key] = rep
        state["current"] = key
        return _done(op, name, True, "", state, flags_state, agent_id, extra={
            "report": _clean_str(f"Stored report '{key}'.", max_chars, flags_state),
        })

    # op == "build"
    goal_text, criteria, goal_done, goal_score = _decode_goal(goal, max_chars, flags_state)
    steps, step_counts = _decode_steps(run, steps, max_chars, flags_state)
    flag_rows, no_red, any_red = _decode_flags(flags, max_chars, flags_state)
    costs_out, budget = _decode_costs(costs, flags_state)
    run_val = _parse_value(run)
    drifted = _drift_reported(run_val, flag_rows)

    criterion_counts = {"met": 0, "unmet": 0, "unknown": 0, "total": len(criteria)}
    for c in criteria:
        criterion_counts[c["status"]] = criterion_counts.get(c["status"], 0) + 1

    if time.monotonic() > deadline:
        flags_state["truncated"] = True

    # fixed verdict precedence: unknown -> failed -> partial -> delivered
    if not goal_text or not steps:
        outcome = "unknown"
    elif (step_counts["failed"] == step_counts["total"]
          or (goal_score is not None and goal_score == 0)):
        outcome = "failed"
    elif (criterion_counts["unmet"] or step_counts["failed"] or any_red):
        outcome = "partial"
    elif goal_done and no_red:
        outcome = "delivered"
    else:
        outcome = "partial"  # cannot claim delivered without an explicit done

    # A run is "done" only when it is fully delivered — never for a partial,
    # failed or unknown run, even if the goal carries a stale done=true flag.
    done = outcome == "delivered"
    trustworthy = done and no_red and not drifted
    if goal_score is not None:
        score = goal_score
    else:
        score = round(step_counts["ok"] / step_counts["total"], 4) if step_counts["total"] else 0.0

    # residual gaps: unmet/unknown criteria, failed/pending steps, red flags
    gaps = []
    for c in criteria:
        if c["status"] in ("unmet", "unknown"):
            gaps.append(f"criterion {c['id']}: {c['status']}" +
                        (f" — {c['reason']}" if c["reason"] else ""))
    for s in steps:
        if s["status"] in _FAIL_STATUSES or s["status"] == "pending":
            gaps.append(f"step {s['label']}: {s['status']}" +
                        (f" — {s['summary']}" if s["summary"] else ""))
    for row in flag_rows:
        if row["status"] == "red":
            gaps.append(f"flag {row['name']}: red")
    gaps = [_clean_str(g, max_chars, flags_state) for g in gaps[:max_lines]]

    # deliverables summary (named values, bounded)
    values_val = _parse_value(values)
    deliverables = {}
    if isinstance(values_val, dict):
        for k, v in list(values_val.items())[:max_lines]:
            deliverables[_clean_str(k, 80, flags_state)] = v

    # handoffs
    recipe_hint = ""
    if outcome == "delivered":
        recipe_hint = _json_line(
            {"op": "capture", "run_json": run_val if run_val is not None else {"steps": steps},
             "name": name or "run", "title": goal_text}, max(max_chars * 6, 400), flags_state)
    task_hint = ""
    if gaps:
        task_hint = "\n".join(
            _json_line({"op": "add", "task": g}, max(max_chars * 3, 200), flags_state)
            for g in gaps[:max_lines]
        )
    short = f"{outcome}: {goal_text or 'no goal'} (ok={step_counts['ok']}/{step_counts['total']}, gaps={len(gaps)})"
    notify_hint = _json_line(
        {"action": "send", "title": f"Run report: {outcome}",
         "message": _clean_str(short, max_chars, flags_state)},
        max(max_chars * 4, 300), flags_state)
    answer_hint = ""
    if goal_text and _RESEARCH_RE.search(goal_text):
        answer_hint = _json_line(
            {"op": "render", "title": goal_text, "agent_id": agent_id},
            max(max_chars * 3, 300), flags_state)

    # report template (fixed 7 lines via interface + truncate_lines)
    next_hint = recipe_hint or task_hint or notify_hint
    report_lines = [
        f"Goal: {goal_text or '(none)'}",
        f"Outcome: {outcome}  done={'yes' if done else 'no'}  trustworthy={'yes' if trustworthy else 'no'}  score={score}",
        f"Steps: ok={step_counts['ok']} failed={step_counts['failed']} pending={step_counts['pending']} total={step_counts['total']}",
        f"Criteria: met={criterion_counts['met']} unmet={criterion_counts['unmet']} unknown={criterion_counts['unknown']}",
        f"Gaps: {', '.join(gaps[:4]) if gaps else '(none)'}",
        f"Cost: {', '.join(f'{k}={v}' for k, v in costs_out.items()) if costs_out else '(none)'}",
        f"Next: {_clean_str(next_hint, max_chars, flags_state)}",
    ]
    report_text, rep_trunc, _, _ = truncate_lines(
        "\n".join(report_lines), max_lines=max_lines, max_chars=max(max_chars * max_lines, 1200))
    flags_state["truncated"] = flags_state["truncated"] or rep_trunc
    line_count = len(report_text.splitlines())

    extra = {
        "outcome": outcome, "done": done, "trustworthy": trustworthy, "score": score,
        "step_counts": step_counts, "criteria_counts": criterion_counts,
        "residual_gaps": gaps, "gap_count": len(gaps), "cost_signals": costs_out,
        "report": report_text, "line_count": line_count,
        "recipe_hint": recipe_hint, "task_hint": task_hint,
        "notify_hint": notify_hint, "answer_hint": answer_hint,
    }
    state["last"] = {k: extra.get(k) for k in _REPORT_KEYS if k in extra}
    state["last"]["report_name"] = name
    return _done(op, name, True, "", state, flags_state, agent_id, extra=extra)


_REPORT_KEYS = (
    "outcome", "done", "trustworthy", "score", "step_counts", "criteria_counts",
    "residual_gaps", "gap_count", "cost_signals", "report", "line_count",
    "recipe_hint", "task_hint", "notify_hint", "answer_hint",
)


def _done(op, name, ok, err, state, flags, agent_id, extra=None) -> dict:
    result = {
        "success": ok,
        "op": op,
        "report_name": name if op in ("set", "get") else "",
        "outcome": "unknown", "done": False, "trustworthy": False, "score": 0.0,
        "step_counts": {"ok": 0, "failed": 0, "pending": 0, "total": 0},
        "criteria_counts": {"met": 0, "unmet": 0, "unknown": 0, "total": 0},
        "residual_gaps": [], "gap_count": 0, "cost_signals": {},
        "report": "", "line_count": 0,
        "recipe_hint": "", "task_hint": "", "notify_hint": "", "answer_hint": "",
        "truncated": flags["truncated"],
        "error": err,
        "agent_id": agent_id,
        "state_json": _state_str(state),
    }
    if extra:
        result.update(extra)
    result["past_action_summary"] = (
        f"run_report: {op} -> outcome={result.get('outcome')} "
        f"done={'yes' if result.get('done') else 'no'} "
        f"gaps={result.get('gap_count', 0)} lines={result.get('line_count', 0)}"
    ) if ok else f"run_report failed: {err}"
    return result


# --------------------------------------------------------------------------- #
# interface + handler
# --------------------------------------------------------------------------- #
def generate_run_report_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")
    res = result if isinstance(result, dict) else {}

    request_lines = []
    agent = _clean_str(params.get("agent_id") or res.get("agent_id"), 64)
    if agent:
        request_lines.append(f"  Agent: {agent}")
    op = _clean_str(params.get("op") or res.get("op"), 24)
    if op:
        request_lines.append(f"  Op: {op}")

    def success_lines(r: dict):
        lines = [
            f"  Outcome: {r.get('outcome', '?')}  Done: {'yes' if r.get('done') else 'no'}  "
            f"Trustworthy: {'yes' if r.get('trustworthy') else 'no'}  Score: {r.get('score', 0)}"
        ]
        sc = r.get("step_counts") or {}
        cc = r.get("criteria_counts") or {}
        lines.append(f"  Steps: ok={sc.get('ok', 0)} failed={sc.get('failed', 0)} "
                     f"pending={sc.get('pending', 0)}  Criteria: met={cc.get('met', 0)} "
                     f"unmet={cc.get('unmet', 0)}")
        if r.get("report"):
            lines.append("  " + _clean_str(r.get("report"), 600))
        if r.get("residual_gaps"):
            lines.append("  Gaps: " + ", ".join(str(x) for x in r["residual_gaps"][:4]))
        for row in r.get("rows", [])[:16]:
            if isinstance(row, dict) and "label" in row:
                lines.append(f"  - {row.get('label')}: {row.get('outcome', '')}")
        if r.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "run_report", tab_label, request_lines,
        res if res else None, success_lines,
        'Not executed yet. Execute with {"goal_json":{text,criteria},"run_json":{steps}}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class RunReportHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_run_report_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        if not config and agent_id and ctx is not None:
            try:
                config = ctx.get_app_config(agent_id, "run_report") or {}
            except Exception:
                config = {}
        if not isinstance(config, dict):
            config = {}

        state = params.get("state_json")
        if not isinstance(state, (dict, str)):
            state = None
            for tab in _live_tabs(ctx, agent_id):
                if tab.get("app_id") == "run_report" and (
                    not tab_label or tab.get("tab_label") == tab_label
                ):
                    candidate = tab["params"].get("state_json")
                    if isinstance(candidate, (dict, str)):
                        state = candidate
                        break

        result = execute_build(
            state_json=state,
            op=params.get("op", "build") or "build",
            goal=params.get("goal_json"),
            run=params.get("run_json"),
            steps=params.get("steps_json"),
            flags=params.get("flags_json"),
            values=params.get("values_json"),
            costs=params.get("costs_json"),
            name=params.get("name", ""),
            report_json=params.get("report_json"),
            max_lines=params.get("max_lines", config.get("max_lines", _DEFAULT_MAX_LINES)),
            max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=agent_id,
        )
        if tab_label and result.get("success"):
            stored = {
                k: v for k, v in result.items()
                if not k.startswith("_") and k != "state_json"
            }
            result["_update_tabs"] = [{
                "app_id": "run_report",
                "tab_label": tab_label,
                "params": {
                    "result": stored,
                    "state_json": result.get("state_json", ""),
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "run_report ran"
        return f"run_report failed: {result.get('error', 'unknown error')}"


# --------------------------------------------------------------------------- #
# read-only live-tab fallback (duck-typed; mirrors branch_merge pattern)
# --------------------------------------------------------------------------- #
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


def _live_tabs(ctx, agent_id: str, max_tabs: int = 40) -> list[dict]:
    """Read the agent's open tabs through the injected context (read-only)."""
    if not agent_id or ctx is None:
        return []
    list_tabs = getattr(ctx, "list_open_tabs", None)
    if callable(list_tabs):
        try:
            rows = list_tabs(agent_id, max_tabs=max_tabs)
            if isinstance(rows, list):
                return [_normalise_tab(r) for r in rows]
        except Exception:
            pass
    mgr = getattr(ctx, "_agent_app_mgr", None)
    records = None
    finder = getattr(mgr, "list_open_apps", None)
    if callable(finder):
        try:
            records = finder(agent_id)
        except Exception:
            records = None
    if records is None:
        query = getattr(getattr(mgr, "_svc", None), "query", None)
        if callable(query):
            try:
                records = query(
                    "SELECT app_id, tab_label, params FROM agent_open_apps "
                    "WHERE agent_id = ? ORDER BY opened_at LIMIT ?",
                    (agent_id, max_tabs),
                )
            except Exception:
                records = None
    return [_normalise_tab(r) for r in (records or [])]
