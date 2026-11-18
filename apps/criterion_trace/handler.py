"""Read-only criterion-to-evidence tracer for composed runs.

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
`trace` joins a goal_gate-shaped criteria set to a run_log-shaped step trace
(plus step_check rows and handoff_card values), matching by explicit links first
then field-token overlap, and classifies each criterion
satisfied|partial|unsatisfied|unknown with a reason and evidence snippet. It
emits counts, a done flag, an ordered redo_queue, orphan criteria and ready-to-
paste run_checkpoint / failure_recovery / edit_plan / goal_gate handoffs.

Links + the last report live in this app's own tab via `_update_tabs` — the tab
is the single source of truth (issue #115), so no process-global dict is used.
It only joins supplied JSON and emits params — it never opens, runs or mutates
another tab; no network/filesystem/shell I/O. Absence is never a guessed pass.
"""
from __future__ import annotations

import json
import re
import time
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_text, truncate_lines
from core.app.app_manager import AppHandler

_DEFAULT_MIN_OVERLAP = 1
_HARD_MIN_OVERLAP = 6
_DEFAULT_MAX_STEPS = 30
_HARD_MAX_STEPS = 60
_DEFAULT_MAX_ROWS = 20
_HARD_MAX_ROWS = 40
_DEFAULT_MAX_CHARS = 180
_HARD_MAX_CHARS = 400
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_INTERFACE_LINES = 50
_VALID_OPS = ("trace", "set_links", "list", "clear")
_VERDICTS = ("satisfied", "partial", "unsatisfied", "unknown")
_VALID_CONDITIONS = frozenset({
    "eq", "ne", "contains", "gt", "lt", "exists", "non_empty", "count_at_least",
})
_FAILED_STATUSES = frozenset({"failed", "fail", "error", "errored", "failure"})
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_TOKEN_RE = re.compile(r"[a-z0-9]+")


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


def _clean_str(value, max_chars: int = 200) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = _CONTROL_RE.sub(" ", text)
    text, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text.strip()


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


def _json_line(obj, max_chars: int) -> str:
    try:
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        text = str(obj)
    text, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text


def _parse_json(raw, expected, empty):
    """Decode raw (native value or JSON string) into expected type.

    Returns (value, truncated). None value => malformed (caller emits a clean
    error). Empty input returns `empty` (a fresh copy supplied by the caller).
    """
    if raw is None or raw == "" or raw == [] or raw == {}:
        return (empty, False)
    if isinstance(raw, expected):
        return (raw, False)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return (None, False)
        if isinstance(parsed, expected):
            return (parsed, False)
        return (None, False)
    return (None, False)


def _norm_scalar(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
            return "non-finite:" + str(value)
        return value
    if isinstance(value, str):
        return value.strip()
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _capped_value(value, max_chars: int):
    """Return (value, truncated) with long strings bounded."""
    if isinstance(value, str):
        out, was, _ = truncate_text(value, max_chars=max_chars, marker="...")
        return out, was
    return value, False


def _eval_condition(op: str, observed, expected, max_chars: int):
    """Return (status, reason) for a bound observation (goal_gate vocabulary)."""
    if op == "exists":
        return "met", "key present"
    if op == "non_empty":
        empty = (observed is None
                 or (isinstance(observed, str) and not observed.strip())
                 or (isinstance(observed, (list, dict)) and not observed))
        return ("unmet", "value is empty") if empty else ("met", "non-empty value")
    if op == "count_at_least":
        need = _clamp_int(expected, 0, 0, 10 ** 9)
        if isinstance(observed, (int, float)) and not isinstance(observed, bool):
            got = observed
        elif isinstance(observed, (list, str, dict)):
            got = len(observed)
        else:
            return "unmet", "observed value is not countable"
        return (("met", f"count={got} >= {need}") if got >= need
                else ("unmet", f"count={got} < {need}"))
    if op in ("eq", "ne"):
        same = _norm_scalar(observed) == _norm_scalar(expected)
        ok = same if op == "eq" else not same
        return (("met", "values equal") if ok else ("unmet", "values differ"))
    if op == "contains":
        if isinstance(observed, str):
            ok = str(expected).lower() in observed.lower()
        elif isinstance(observed, (list, dict)):
            try:
                ok = expected in observed
            except TypeError:
                ok = False
        else:
            ok = False
        return (("met", "contains value") if ok else ("unmet", "does not contain value"))
    if op in ("gt", "lt"):
        try:
            a, b = float(observed), float(expected)
        except (TypeError, ValueError):
            return "unmet", "non-numeric operand"
        ok = a > b if op == "gt" else a < b
        sym = ">" if op == "gt" else "<"
        return (("met", f"{a} {sym} {b}") if ok else ("unmet", f"{a} !{sym}= {b}"))
    return "unknown", f"unhandled condition {op}"


def _tokens(text) -> set[str]:
    """Lowercase alphanumeric word tokens (dotted paths split too)."""
    if text is None:
        return set()
    return set(_TOKEN_RE.findall(str(text).lower()))


def _dotted(obj, path: str):
    """Return (found, value) for a dotted a.b.0.c path into dict/list data."""
    if not isinstance(path, str) or not path.strip():
        return False, None
    cur = obj
    for part in path.strip().split(".")[:_HARD_MIN_OVERLAP + 4]:
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return False, None
    return True, cur


def _clean_criteria(goal, max_chars: int, max_rows: int):
    """Return (criteria, truncated, error)."""
    if not isinstance(goal, dict) or not goal:
        return [], False, "goal_json must be a non-empty goal object."
    criteria_raw = goal.get("criteria")
    if not isinstance(criteria_raw, list) or not criteria_raw:
        return [], False, "goal requires a non-empty 'criteria' list."
    out = []
    truncated = False
    for raw in criteria_raw:
        if not isinstance(raw, dict):
            truncated = True
            continue
        cid = _clean_str(raw.get("id"), 64)
        if not cid:
            return [], truncated, "Each criterion requires a non-empty 'id'."
        check = raw.get("check") if isinstance(raw.get("check"), dict) else raw
        condition = _clean_str(check.get("condition") or check.get("op"), 24).lower()
        if condition not in _VALID_CONDITIONS:
            return [], truncated, f"Criterion '{cid}' has unknown condition '{condition}'."
        source = _clean_str(check.get("source"), 80)
        field = _clean_str(check.get("field"), 120)
        if not source and not field:
            return [], truncated, f"Criterion '{cid}' needs a 'source' or a 'field'."
        expected, tr = _capped_value(check.get("value"), max_chars)
        truncated = truncated or tr
        if condition in ("gt", "lt"):
            try:
                float(expected)
            except (TypeError, ValueError):
                return [], truncated, f"Criterion '{cid}' needs a numeric 'value' for {condition}."
        if condition == "count_at_least":
            try:
                if int(expected) < 0:
                    raise ValueError
            except (TypeError, ValueError):
                return [], truncated, f"Criterion '{cid}' needs a non-negative integer 'value' for count_at_least."
        out.append({
            "id": cid,
            "condition": condition,
            "source": source,
            "field": field,
            "value": expected,
        })
        if len(out) >= max_rows:
            if len(out) < len(criteria_raw):
                truncated = True
            break
    return out, truncated, None


def _clean_steps(trace, max_steps: int):
    """Return (steps, truncated, error) in execution order."""
    if isinstance(trace, dict):
        raw = trace.get("steps")
    elif isinstance(trace, list):
        raw = trace
    else:
        raw = None
    if not isinstance(raw, list):
        return [], False, None
    out = []
    truncated = False
    for rec in raw:
        if not isinstance(rec, dict):
            truncated = True
            continue
        if len(out) >= max_steps:
            truncated = True
            break
        label = _clean_str(rec.get("step") or rec.get("label"), 80)
        if not label:
            truncated = True
            continue
        fields = rec.get("fields")
        if isinstance(fields, str) and fields.strip():
            try:
                fields = json.loads(fields)
            except (ValueError, TypeError):
                fields = {}
        if not isinstance(fields, dict):
            fields = {}
        out.append({
            "step": label,
            "app_id": _clean_str(rec.get("app_id"), 64),
            "status": _clean_str(rec.get("status"), 32),
            "summary": _clean_str(rec.get("summary"), 200),
            "fields": fields,
        })
    return out, truncated, None


def _record_list(raw, kind: str):
    """Decode checks/cards JSON list of objects, or None when malformed."""
    value, _ = _parse_json(raw, list, [])
    if value is None:
        return None
    out = []
    for rec in value:
        if isinstance(rec, dict):
            out.append(rec)
    return out


def _seed_state(value) -> dict:
    """Parse a state seed/transplant into {links:{...}, last:{...}|None}."""
    if isinstance(value, str):
        if not value.strip():
            return {"links": {}, "last": None}
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return {"links": {}, "last": None}
    if isinstance(value, dict) and "links" in value:
        links_raw = value.get("links")
        last = value.get("last")
    else:
        links_raw, last = value, None
    links = {}
    if isinstance(links_raw, dict):
        for cid, steps in links_raw.items():
            key = _clean_str(cid, 64)
            if not key:
                continue
            if isinstance(steps, str):
                steps = [steps]
            if isinstance(steps, list):
                links[key] = [_clean_str(s, 80) for s in steps if _clean_str(s, 80)][:_HARD_MAX_STEPS]
    return {"links": links, "last": last if isinstance(last, dict) else None}


def _state_str(state: dict) -> str:
    return _json_line(state, 16000)


def _find_owner(criterion, steps, links, min_overlap):
    """Return matched step indices (trace order) by explicit link else token overlap."""
    cid = criterion["id"]
    key = cid.lower()
    explicit = None
    for link_id, labels in links.items():
        if link_id.lower() == key:
            explicit = {str(s).lower() for s in labels}
            break
    matched = []
    if explicit is not None:
        for idx, step in enumerate(steps):
            if step["step"].lower() in explicit:
                matched.append(idx)
        return matched
    ctokens = _tokens(criterion.get("field")) | _tokens(criterion.get("source"))
    if not ctokens:
        return []
    for idx, step in enumerate(steps):
        stokens = set()
        for k in step["fields"].keys():
            stokens |= _tokens(k)
        stokens |= _tokens(step.get("summary"))
        if len(ctokens & stokens) >= min_overlap:
            matched.append(idx)
    return matched


def _observe(criterion, step, checks, cards):
    """Return (found, value, evidence) for a criterion against one step."""
    field = criterion.get("field") or criterion.get("source")
    found, value = _dotted(step["fields"], field)
    if found:
        short, _ = _capped_value(value, 120)
        return True, value, f"{field}={_clean_str(short, 60)}"
    # step_check binding may supply the observed field
    for row in checks:
        if str(row.get("label", "")).lower() != step["step"].lower():
            continue
        binding = row.get("binding")
        if isinstance(binding, dict):
            f, v = _dotted(binding, field)
            if f:
                short, _ = _capped_value(v, 120)
                return True, v, f"{field}={_clean_str(short, 60)}"
    # handoff_card values may supply the observed field by name
    for card in cards:
        name = _clean_str(card.get("name"), 80)
        if name and name.lower() == field.lower():
            v = card.get("value")
            short, _ = _capped_value(v, 120)
            return True, v, f"{name}={_clean_str(short, 60)}"
    return False, None, ""


def _step_failed(step, checks) -> bool:
    if step.get("status", "").lower() in _FAILED_STATUSES:
        return True
    for row in checks:
        if str(row.get("label", "")).lower() != step["step"].lower():
            continue
        if row.get("passed") is False:
            return True
    return False


def _recovery_hint(step, criterion, name, max_chars: int) -> str:
    hint = {
        "op": "decide",
        "app_id": step.get("app_id", ""),
        "error_kind": step.get("status") or "step_check_failed",
        "step": step["step"],
        "attempt": 1,
        "run_id": name,
    }
    return "failure_recovery.decide " + _json_line(hint, max(max_chars * 3, 120))


def execute_criterion_trace(
    *,
    state_json=None,
    op="trace",
    goal_json=None,
    trace_json=None,
    checks_json=None,
    cards_json=None,
    links_json=None,
    min_overlap=_DEFAULT_MIN_OVERLAP,
    max_rows=_DEFAULT_MAX_ROWS,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=_DEFAULT_TIMEOUT,
    agent_id="",
) -> dict:
    agent_id = _clean_str(agent_id, 64)
    state = _seed_state(state_json) if state_json else {"links": {}, "last": None}
    truncated = False
    empty_counts = {v: 0 for v in _VERDICTS}

    def done(ok, err="", *, extra=None):
        result = {
            "success": ok,
            "op": op,
            "rows": [],
            "counts": dict(empty_counts),
            "done": False,
            "score": 0.0,
            "redo_queue": [],
            "orphan_criteria": [],
            "resume_hint": "",
            "recovery_hint": "",
            "plan_hint": "",
            "capture_hint": "",
            "report": "",
            "links": state.get("links", {}),
            "truncated": truncated,
            "error": err,
            "agent_id": agent_id,
            "state_json": _state_str(state),
            "past_action_summary": (
                f"criterion_trace: {op} -> "
                f"criteria={len(extra.get('rows', [])) if extra else 0} "
                f"done={(extra or {}).get('done', False)} "
                f"redo={len((extra or {}).get('redo_queue', []))}"
            ) if ok else f"criterion_trace failed: {err}",
        }
        if extra:
            result.update(extra)
        return result

    # Clean validation errors on bad op / caps (never crash).
    op = op if isinstance(op, str) else ""
    if op not in _VALID_OPS:
        return done(False, f"Invalid op {op!r}; expected one of {list(_VALID_OPS)}.")
    parsed = {}
    for key, value, default in (
        ("min_overlap", min_overlap, _DEFAULT_MIN_OVERLAP),
        ("max_rows", max_rows, _DEFAULT_MAX_ROWS),
        ("max_chars", max_chars, _DEFAULT_MAX_CHARS),
        ("timeout_seconds", timeout_seconds, _DEFAULT_TIMEOUT),
    ):
        n = _parse_int(value)
        if n is None:
            return done(False, f"{key} must be an integer.")
        parsed[key] = n
    min_overlap = _clamp_int(parsed["min_overlap"], _DEFAULT_MIN_OVERLAP, 1, _HARD_MIN_OVERLAP)
    max_rows = _clamp_int(parsed["max_rows"], _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS)
    max_chars = _clamp_int(parsed["max_chars"], _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(parsed["timeout_seconds"], _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    deadline = time.monotonic() + timeout_seconds

    if op == "clear":
        state = {"links": {}, "last": None}
        return done(True)

    if op == "list":
        return done(True, extra={
            "last": state.get("last"),
            "report": "Last report (or empty)." if state.get("last") else "No report stored yet.",
        })

    if op == "set_links":
        links_value, _ = _parse_json(links_json, dict, {})
        if links_value is None:
            return done(False, "links_json must be an object {criterion_id:[step,...]}.")
        fresh = _seed_state({"links": links_value})
        state["links"] = fresh["links"]
        return done(True, extra={
            "report": f"Stored ownership for {len(state['links'])} criteria.",
            "links": state["links"],
        })

    # op == "trace"
    goal, tr = _parse_json(goal_json, dict, {})
    if goal is None:
        return done(False, "goal_json must be a JSON object.")
    truncated = truncated or tr
    trace, tr = _parse_json(
        trace_json, dict if trace_json in (None, "", {}, "{}") else (dict, list), {},
    )
    if trace is None:
        return done(False, "trace_json must be a JSON object or list of steps.")
    truncated = truncated or tr

    checks = _record_list(checks_json, "checks")
    if checks is None:
        return done(False, "checks_json must be a JSON list of step_check rows.")
    cards = _record_list(cards_json, "cards")
    if cards is None:
        return done(False, "cards_json must be a JSON list of handoff_card values.")

    inline_links, _ = _parse_json(links_json, dict, {})
    if inline_links is None:
        return done(False, "links_json must be an object {criterion_id:[step,...]}.")
    links = inline_links if inline_links else state.get("links", {})

    criteria, tr, err = _clean_criteria(goal, max_chars, max_rows)
    truncated = truncated or tr
    if err:
        return done(False, err)
    steps, tr, err = _clean_steps(trace, _HARD_MAX_STEPS)
    truncated = truncated or tr
    if err:
        return done(False, err)

    counts = dict(empty_counts)
    rows = []
    orphan = []
    redo_order = []  # (trace_index, step, reason, {criterion_ids})
    redo_by_index = {}

    for criterion in criteria:
        if time.monotonic() > deadline:
            truncated = True
            break
        owners = _find_owner(criterion, steps, links, min_overlap)
        if not owners:
            verdict = "unknown"
            reason = "no owning step (orphan criterion)"
            evidence = ""
            orphan.append(criterion["id"])
        else:
            found = False
            value = None
            evidence = ""
            used_step = steps[owners[0]]
            for idx in owners:
                f, v, ev = _observe(criterion, steps[idx], checks, cards)
                if f:
                    found, value, evidence, used_step = True, v, ev, steps[idx]
                    break
            if _step_failed(used_step, checks):
                verdict = "unsatisfied"
                reason = f"owning step '{used_step['step']}' failed"
            elif not found:
                verdict = "partial"
                reason = f"owning step ran but field '{criterion.get('field') or criterion.get('source')}' not observed"
            else:
                status, why = _eval_condition(
                    criterion["condition"], value, criterion.get("value"), max_chars,
                )
                verdict = "satisfied" if status == "met" else "unsatisfied"
                reason = _clean_str(why, max_chars)
        counts[verdict] += 1
        rows.append({
            "id": criterion["id"],
            "verdict": verdict,
            "matched_steps": [steps[i]["step"] for i in owners][:_HARD_MAX_STEPS],
            "evidence": _clean_str(evidence, max_chars),
            "reason": _clean_str(reason, max_chars),
        })
        if verdict in ("unsatisfied", "partial"):
            for idx in owners:
                entry = redo_by_index.get(idx)
                if entry is None:
                    entry = {
                        "index": idx,
                        "step": steps[idx]["step"],
                        "app_id": steps[idx].get("app_id", ""),
                        "reason": reason,
                        "criterion_ids": [],
                        "failed": _step_failed(steps[idx], checks),
                        "criterion": criterion,
                    }
                    redo_by_index[idx] = entry
                    redo_order.append(entry)
                if criterion["id"] not in entry["criterion_ids"]:
                    entry["criterion_ids"].append(criterion["id"])

    if len(rows) > max_rows:
        rows = rows[:max_rows]
        truncated = True
    if len(orphan) > max_rows:
        orphan = orphan[:max_rows]
        truncated = True

    total = sum(counts.values())
    done_flag = total > 0 and counts["satisfied"] == total
    score = round(counts["satisfied"] / max(1, total), 4)

    redo_queue = []
    for entry in sorted(redo_order, key=lambda e: e["index"]):
        if len(redo_queue) >= max_rows:
            truncated = True
            break
        redo_queue.append({
            "step": entry["step"],
            "app_id": entry["app_id"],
            "reason": _clean_str(entry["reason"], max_chars),
            "criterion_ids": entry["criterion_ids"][:max_rows],
        })

    resume_hint = recovery_hint = plan_hint = capture_hint = ""
    report = ""
    if done_flag:
        report = f"All {total} criteria satisfied; no repair needed."
    elif redo_queue:
        first = redo_queue[0]
        # locate the entry for the first redo step to reuse its criterion
        first_criterion = None
        for entry in redo_order:
            if entry["step"] == first["step"]:
                first_criterion = entry["criterion"]
                if entry["failed"]:
                    recovery_hint = _recovery_hint(steps[entry["index"]], entry["criterion"], "default", max_chars)
                break
        all_steps = [s["step"] for s in steps]
        first_pos = all_steps.index(first["step"]) if first["step"] in all_steps else 0
        resume = {
            "op": "resume",
            "run_id": "default",
            "steps_json": _json_line(all_steps[:max_rows], max(max_chars * 3, 120)),
            "completed_json": _json_line(all_steps[:first_pos], max(max_chars * 3, 120)),
        }
        resume_hint = "run_checkpoint.resume " + _json_line(resume, max(max_chars * 3, 120))
        plan = {
            "op": "build",
            "target": first.get("app_id") or first["step"],
            "strategy": "behavior",
            "id": first["step"],
        }
        plan_hint = "edit_plan.build " + _json_line(plan, max(max_chars * 3, 120))
        obs = {}
        if first_criterion is not None:
            fld = first_criterion.get("field") or first_criterion.get("source") or first_criterion["id"]
            obs[fld] = first_criterion.get("value")
        capture = {"op": "capture", "name": "default", "observations": obs}
        capture_hint = "goal_gate.capture " + _json_line(capture, max(max_chars * 3, 120))
        report = f"{total - counts['satisfied']} of {total} criteria unmet; redo: " + ", ".join(
            r["step"] for r in redo_queue[:max_rows]
        )
    else:
        report = "No owning steps to redo; all unresolved criteria are orphans."

    extra = {
        "rows": rows,
        "counts": counts,
        "done": done_flag,
        "score": score,
        "redo_queue": redo_queue,
        "orphan_criteria": orphan,
        "resume_hint": resume_hint,
        "recovery_hint": recovery_hint,
        "plan_hint": plan_hint,
        "capture_hint": capture_hint,
        "report": report,
        "truncated": truncated,
    }
    state["last"] = {
        "rows": rows[:max_rows],
        "counts": counts,
        "done": done_flag,
        "score": score,
        "redo_queue": redo_queue[:max_rows],
        "orphan_criteria": orphan[:max_rows],
        "report": report,
    }
    return done(True, extra=extra)


def generate_criterion_trace_interface(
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

    def success_lines(r: dict):
        c = r.get("counts", {}) or {}
        lines = [
            f"  Criteria: {sum(c.values())}  Satisfied: {c.get('satisfied', 0)}  "
            f"Partial: {c.get('partial', 0)}  Unsatisfied: {c.get('unsatisfied', 0)}  "
            f"Unknown: {c.get('unknown', 0)}  Done: {'yes' if r.get('done') else 'no'}  "
            f"Score: {r.get('score', 0.0)}"
        ]
        for row in r.get("rows", [])[:30]:
            if not isinstance(row, dict):
                continue
            steps = ", ".join(row.get("matched_steps", [])) or "-"
            lines.append(
                f"  {row.get('id', '?'):<10} {row.get('verdict', '?'):<12} <- {steps} "
                f"[{row.get('evidence', '')}] - {row.get('reason', '')}"
            )
        if r.get("redo_queue"):
            lines.append("  Redo: " + ", ".join(
                x.get("step", "?") for x in r["redo_queue"] if isinstance(x, dict)
            ))
        if r.get("orphan_criteria"):
            lines.append("  Orphan: " + ", ".join(str(x) for x in r["orphan_criteria"]))
        if r.get("report"):
            lines.append(f"  Report: {_clean_str(r['report'], 200)}")
        for key in ("resume_hint", "recovery_hint", "plan_hint", "capture_hint"):
            if r.get(key):
                lines.append(f"  Next: {_clean_str(r[key], 500)}")
        if r.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "criterion_trace",
        tab_label,
        request_lines,
        res if res else None,
        success_lines,
        'Not executed yet. Run execute with {"goal_json":{"criteria":[{"id":"C1","condition":"non_empty","field":"answer"}]},"trace_json":{"steps":[{"step":"draft","fields":{"answer":"..."}}]}}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class CriterionTraceHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_criterion_trace_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        if not config and agent_id and ctx is not None:
            try:
                config = ctx.get_app_config(agent_id, "criterion_trace") or {}
            except Exception:
                config = {}

        state = params.get("state_json")
        if not isinstance(state, (dict, str)):
            state = None
            for tab in _live_tabs(ctx, agent_id):
                if tab.get("app_id") == "criterion_trace" and (
                    not tab_label or tab.get("tab_label") == tab_label
                ):
                    candidate = tab["params"].get("state_json")
                    if isinstance(candidate, (dict, str)):
                        state = candidate
                        break

        result = execute_criterion_trace(
            state_json=state,
            op=params.get("op", "trace") or "trace",
            goal_json=params.get("goal_json"),
            trace_json=params.get("trace_json"),
            checks_json=params.get("checks_json", "[]"),
            cards_json=params.get("cards_json", "[]"),
            links_json=params.get("links_json", "{}"),
            min_overlap=params.get("min_overlap", config.get("min_overlap", _DEFAULT_MIN_OVERLAP)),
            max_rows=params.get("max_rows", config.get("max_rows", _DEFAULT_MAX_ROWS)),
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
                "app_id": "criterion_trace",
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
            return result.get("past_action_summary") or "criterion_trace ran"
        return f"criterion_trace failed: {result.get('error', 'unknown error')}"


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
    return [_normalise_tab(r, 200) for r in (records or [])]
