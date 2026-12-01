"""Unified pre-launch decision app (ideate dept).

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
One `mode` param selects the decision lens, all read-only and offline:

* ``outcome`` (folds goal_gate): set acceptance criteria, capture observation
  snapshots, eval each criterion to met/unmet/unknown with a done flag, a
  score, a compact row list, unmet ids and a ready-to-paste next action.
* ``score`` (folds change_scorecard): normalize dev-gate flags to
  pass/fail/unknown rows, a blocking list, a ready flag and a score, with
  paste-ready commit_message / git next actions.
* ``join`` (folds the queued launch_gate): normalize every upstream lens
  report to pass|warn|block|missing|unknown, then emit one
  go|conditional|no-go decision with blocking rows naming the owning step.

Only the outcome lens carries tab-state (goal registry + observations), echoed
back to this tab. No execution, no writes, no network, no new shared helper.
"""
from __future__ import annotations

import json
from typing import Optional

from apps._lib.interface import build_interface, tab_result, action_summary
from apps._lib.output import truncate_lines
from core.app.app_manager import AppHandler
from apps._lib.results import failure_result

_APP_ID = "launch_decision"
_INTERFACE_LINES = 50
_INTERFACE_CHARS = 7000
_MAX_FIELD_DEPTH = 12

_DEFAULT_MAX_ROWS = 20
_HARD_MAX_ROWS = 50
_DEFAULT_MAX_CHARS = 300
_HARD_MAX_CHARS = 1000

_MODES = ("outcome", "score", "join")
_OPS = ("run", "list", "clear")
_VALID_OPS = frozenset({"eq", "ne", "contains", "gt", "lt", "exists", "non_empty", "count_at_least"})
_VALID_UNMET = ("replan", "resume", "refine_question", "report")
_MARKS = {"met": "v", "unmet": "x", "unknown": "?", "pass": "v", "fail": "x",
          "warn": "!", "block": "x", "missing": "-", "warn_row": "!"}

# ---- score mode (from change_scorecard) -------------------------------------
# Issue #261: the gate names must be live app ids — the consolidation removed
# test_report/lint_report/secret_scan/diff_review/scope_guard/dep_guard/
# assertion_audit/error_path_audit. The survivors and their pass flags:
# diagnose(report).ok, code_scan(clean), code_gate(clean), flaky_detector
# (trustworthy_run), api_diff(safe), test_coverage_map (generic flags).
_EXTRACTION = {
    "diagnose": ("ok",), "flaky_detector": ("trustworthy_run",),
    "code_scan": ("clean",), "code_gate": ("clean",),
    "api_diff": ("safe",), "test_coverage_map": ("ok",),
}
_GENERIC_FLAGS = ("ok", "ready", "clean", "safe", "pass", "done")
_REQUIRED_DEFAULT = (
    "diagnose", "flaky_detector", "code_scan", "code_gate", "api_diff",
)
_STATUS_RANK = {"fail": 0, "unknown": 1, "pass": 2}

# ---- join mode (from launch_gate) ------------------------------------------
_JOIN_REQUIRED = (
    "shape", "order", "waves", "readiness", "dryrun", "policy", "outcome", "score",
)
_PASS_WORDS = {"pass", "ok", "ready", "clean", "safe", "done", "green", "true", "yes", "met"}
_WARN_WORDS = {"warn", "warning", "conditional", "partial", "yellow"}
_BLOCK_WORDS = {"block", "fail", "failed", "red", "no-go", "nogo", "false", "no", "unmet"}
_MISSING_WORDS = {"missing", "absent", "not supplied", "not_provided"}


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _cap(text, max_chars: int):
    s = "" if text is None else str(text)
    if len(s) <= max_chars:
        return s, False
    return s[:max_chars], True


def _clean_str(value, max_chars: int = 200) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    return _cap(text.strip(), max_chars)[0]


def _json_line(obj, max_chars: int) -> str:
    """Variant: plain slice via _cap (no marker) (issue #158 stand-in).

    Local until gate lands apps._lib.output.json_line; keep output byte-identical.
    """
    try:
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        text = str(obj)
    return _cap(text, max_chars)[0]


def _decode_object(raw, label: str):
    if raw in (None, ""):
        return {}
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError) as e:
            raise ValueError(f"invalid {label} JSON: {e}")
        if not isinstance(parsed, dict):
            raise ValueError(f"{label} must be an object")
        return parsed
    raise ValueError(f"{label} must be an object or JSON string")


def _decode_list(raw, label: str) -> list:
    if raw in (None, ""):
        return []
    if isinstance(raw, (list, tuple)):
        return list(raw)
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError) as e:
            raise ValueError(f"invalid {label} JSON: {e}")
        if not isinstance(parsed, list):
            raise ValueError(f"{label} must be a list")
        return parsed
    raise ValueError(f"{label} must be a list or JSON string")


def _dotted(obj, path: str):
    if not isinstance(path, str) or not path.strip():
        return False, None
    cur = obj
    for part in path.strip().split(".")[:_MAX_FIELD_DEPTH]:
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return False, None
    return True, cur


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
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return str(value)


def _capped_value(value, max_chars: int):
    if value is None or isinstance(value, bool):
        return value, False
    if isinstance(value, (int, float)):
        if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
            return _clean_str(str(value), max_chars), True
        return value, False
    if isinstance(value, str):
        out = _cap(value, max_chars)[0]
        return out, out != value
    return _cap(_json_line(value, max_chars), max_chars)[0], True


# ============================================================================
# shared result shape
# ============================================================================
def _blank(mode: str, op: str, agent_id: str, truncated: bool = False) -> dict:
    return {
        "success": True, "mode": mode, "op": op, "done": False, "ready": False,
        "verdict": "", "score": "0/0", "counts": {}, "rows": [], "unmet": [],
        "blocking": [], "warnings": [], "missing": [], "next_hint": "",
        "workflow_hint": "", "task_hint": "", "notify_hint": "",
        "truncated": truncated, "error": "", "state_json": "", "agent_id": agent_id,
        "past_action_summary": "",
    }


def _fail(mode: str, op: str, agent_id: str, error: str) -> dict:
    res = _blank(mode, op, agent_id)
    cleaned = _clean_str(error, 300)
    out = failure_result("launch_decision", cleaned, defaults=res,
                         summary=f"{_APP_ID}/{mode} failed: {cleaned}")
    res.update(out)
    return res


def _finalize(res: dict, summary: str) -> dict:
    res["past_action_summary"] = summary
    return res


# ============================================================================
# outcome mode (folds goal_gate)
# ============================================================================
def _seed_state(raw):
    parsed = _decode_object(raw, "state_json")
    goals = parsed.get("goals") if isinstance(parsed.get("goals"), dict) else {}
    observations = parsed.get("observations") if isinstance(parsed.get("observations"), dict) else {}
    context = parsed.get("context") if isinstance(parsed.get("context"), dict) else {}
    return {
        "goals": {str(k): v for k, v in goals.items() if isinstance(v, dict)},
        "current": _clean_str(parsed.get("current"), 80),
        "observations": dict(observations),
        # Issue #393: persist goal context so bare-field criteria survive turns.
        "context": dict(context),
    }


def _state_str(state) -> str:
    return _json_line(state, 12000)


def _clean_criterion(raw, max_chars: int):
    if not isinstance(raw, dict):
        return None, "Each criterion must be an object."
    cid = _clean_str(raw.get("id"), 64)
    if not cid:
        return None, "Each criterion requires a non-empty 'id'."
    label = _clean_str(raw.get("label"), 80) or cid
    check = raw.get("check") if isinstance(raw.get("check"), dict) else raw
    if not isinstance(check, dict):
        return None, f"Criterion '{cid}' requires a 'check' object."
    op = _clean_str(check.get("op"), 24).lower()
    if op not in _VALID_OPS:
        return None, f"Criterion '{cid}' has unknown condition op '{op}'."
    source = _clean_str(check.get("source"), 80)
    field = _clean_str(check.get("field"), 120)
    if not source and not field:
        return None, f"Criterion '{cid}' needs a 'source' or a bare 'field'."
    expected = check.get("value")
    if op in ("gt", "lt"):
        try:
            float(expected)
        except (TypeError, ValueError):
            return None, f"Criterion '{cid}' needs a numeric 'value' for {op}."
    if op == "count_at_least":
        try:
            if int(expected) < 0:
                raise ValueError
        except (TypeError, ValueError):
            return None, f"Criterion '{cid}' needs a non-negative integer 'value'."
    capped, _ = _capped_value(expected, max_chars)
    return {"id": cid, "label": label,
            "check": {"source": source, "field": field, "op": op, "value": capped}}, None


def _eval_condition(op: str, observed, expected):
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
            ok = expected in observed
        else:
            ok = False
        return (("met", "contains value") if ok else ("unmet", "does not contain value"))
    if op in ("gt", "lt"):
        try:
            a, b = float(observed), float(expected)
        except (TypeError, ValueError):
            return "unmet", "non-numeric operand"
        ok = a > b if op == "gt" else a < b
        return (("met", f"{a} {'>' if op == 'gt' else '<'} {b}") if ok
                else ("unmet", "comparison failed"))
    return "unknown", f"unhandled condition {op}"


def _next_hint(on_unmet: str, unmet_ids: list, goal: dict, header: str, max_chars: int) -> str:
    # Issue #261: every emitted next action must target a live app id.
    if on_unmet == "resume":
        return _json_line({"app_id": "run_control", "params": {
            "mode": "checkpoint", "op": "resume",
            "run_id": goal.get("id", "")}}, max_chars)
    if on_unmet == "refine_question":
        return _json_line({"app_id": "research_loop", "params": {
            "mode": "plan", "goal": goal.get("text", "")}}, max_chars)
    if on_unmet == "report":
        return _json_line({"app_id": "notify", "params": {
            "action": "send", "message": header}}, max_chars)
    return _json_line({"app_id": "plan_rehearsal", "params": {
        "mode": "readiness", "goal_id": goal.get("id", ""),
        "issues": unmet_ids}}, max_chars)


def _outcome(params: dict, state: dict, op: str, max_rows: int, max_chars: int,
             on_unmet: str, agent_id: str) -> dict:
    res = _blank("outcome", op, agent_id)
    truncated = False

    def current():
        gid = state.get("current") or ""
        if gid and gid in state["goals"]:
            return state["goals"][gid]
        return {}

    def merge_goal(raw):
        nonlocal truncated
        parsed = _decode_object(raw, "goal_json")
        text = _clean_str(parsed.get("text"), 1000)
        if not text:
            return None, "goal requires a non-empty 'text'."
        raw_criteria = parsed.get("criteria")
        if not isinstance(raw_criteria, list) or not raw_criteria:
            return None, "goal requires a non-empty 'criteria' list."
        gid = _clean_str(parsed.get("id"), 80) or f"goal{len(state['goals']) + 1}"
        criteria = []
        for item in raw_criteria[:max_rows]:
            crit, err = _clean_criterion(item, max_chars)
            if err:
                return None, err
            criteria.append(crit)
        if len(raw_criteria) > max_rows:
            truncated = True
        if not criteria:
            return None, "goal has no valid criteria."
        goal = {"id": gid, "text": text, "criteria": criteria}
        state["goals"][gid] = goal
        state["current"] = gid
        return goal, None

    if op not in _OPS:
        return _fail("outcome", op, agent_id, f"Unknown op: {op!r}.")
    if on_unmet not in _VALID_UNMET:
        return _fail("outcome", op, agent_id, f"Unknown on_unmet value: {on_unmet!r}.")

    if op == "clear":
        state = {"goals": {}, "current": "", "observations": {}, "context": {}}
        res["state_json"] = _state_str(state)
        return _finalize(res, "launch_decision/outcome: cleared")

    if op == "list":
        goals = [{"id": gid, "text": _clean_str(g.get("text"), max_chars),
                  "criteria_count": len(g.get("criteria", []))}
                 for gid, g in list(state["goals"].items())[:max_rows]
                 if isinstance(g, dict)]
        truncated = truncated or len(state["goals"]) > len(goals)
        res["rows"] = goals
        res["counts"] = {"goals": len(goals)}
        res["state_json"] = _state_str(state)
        return _finalize(res, f"launch_decision/outcome: listed {len(goals)} goal(s)")

    # op == run
    goal_raw = params.get("goal_json")
    goal_obj = None
    # Issue #393: seed from stored state so a context supplied on an earlier
    # turn still applies when the caller passes only state_json.
    context = state.get("context") if isinstance(state.get("context"), dict) else {}
    if goal_raw not in (None, ""):
        parsed = _decode_object(goal_raw, "goal_json")
        inline_obs = parsed.get("observations")
        if inline_obs is not None:
            obs_obj = _decode_object(inline_obs, "goal_json.observations")
            for k, v in list(obs_obj.items())[:max_rows]:
                state["observations"][_clean_str(k, 80)] = v
            truncated = truncated or len(obs_obj) > max_rows
        if "context" in parsed:
            context = _decode_object(parsed.get("context"), "goal_json.context")
            state["context"] = dict(context)
        if parsed.get("text") or parsed.get("criteria"):
            goal_obj, err = merge_goal(parsed)
            if err:
                return _fail("outcome", op, agent_id, err)

    goal = goal_obj or current()
    if not goal or not goal.get("criteria"):
        return _fail("outcome", op, agent_id,
                     "No goal with criteria is set (pass goal_json with text+criteria).")

    rows, met, unmet_n, unknown_n, unmet_ids = [], 0, 0, 0, []
    for crit in goal["criteria"][:max_rows]:
        check = crit["check"]
        source, field, condition, expected = (
            check["source"], check["field"], check["op"], check["value"])
        status, reason, observed, found = "unknown", "", None, False
        if source:
            snapshot = state["observations"].get(source)
            if not isinstance(snapshot, dict):
                reason = f"no observation for {source}"
            elif field:
                found, observed = _dotted(snapshot, field)
                if not found and condition == "exists":
                    status, reason = "unmet", f"field '{field}' absent in {source}"
            else:
                found, observed = True, snapshot
        else:
            found, observed = _dotted(context, field)
            if not found and condition == "exists":
                status, reason = "unmet", f"field '{field}' absent in context"
        if found and status == "unknown":
            status, reason = _eval_condition(condition, observed, expected)
        obs_text, was = _capped_value(observed, max_chars)
        truncated = truncated or was
        exp_text, was = _capped_value(expected, max_chars)
        truncated = truncated or was
        rows.append({"id": crit["id"], "label": crit["label"], "status": status,
                     "observed": obs_text, "expected": exp_text,
                     "reason": _clean_str(reason, max_chars)})
        if status == "met":
            met += 1
        elif status == "unmet":
            unmet_n += 1
            unmet_ids.append(crit["id"])
        else:
            unknown_n += 1
            unmet_ids.append(crit["id"])

    truncated = truncated or len(goal["criteria"]) > len(rows)
    crit_n = len(rows)
    score = f"{met}/{crit_n}"
    done = crit_n > 0 and met == crit_n and unmet_n == 0 and unknown_n == 0
    header = f'Goal "{_clean_str(goal.get("text"), max_chars)}": {score} — {"DONE" if done else "INCOMPLETE"}'
    res.update({
        "done": done, "score": score, "rows": rows, "unmet": unmet_ids,
        "counts": {"met": met, "unmet": unmet_n, "unknown": unknown_n, "criteria": crit_n},
        "next_hint": ("goal met — stop here and hand off the current result." if done else
                      _next_hint(on_unmet, unmet_ids, goal, header, max_chars)),
        "state_json": _state_str(state), "truncated": truncated,
    })
    return _finalize(res, f"launch_decision/outcome: done={str(done).lower()} "
                          f"score={score} unmet={unmet_n}")


# ============================================================================
# score mode (folds change_scorecard)
# ============================================================================
def _normalize_gate(name: str, value, overrides: dict, max_chars: int) -> dict:
    detail, capped, file, line = "", False, "", None
    if isinstance(value, bool):
        status, reason = ("pass" if value else "fail"), "boolean flag"
    elif not isinstance(value, dict):
        status, reason = "unknown", "gate result is not an object"
    else:
        flags = _EXTRACTION.get(name)
        status = ""
        if flags is not None:
            for flag in flags:
                if isinstance(value.get(flag), bool):
                    status = "pass" if value[flag] else "fail"
                    reason = f"{flag}={str(value[flag]).lower()}"
                    break
            if not status:
                reason = "no boolean flag (" + "/".join(flags) + ")"
        else:
            explicit = str(value.get("status") or "").strip().lower()
            if explicit in ("pass", "fail", "unknown"):
                status, reason = explicit, "explicit status"
            else:
                for flag in _GENERIC_FLAGS:
                    if isinstance(value.get(flag), bool):
                        status = "pass" if value[flag] else "fail"
                        reason = f"{flag}={str(value[flag]).lower()}"
                        break
                if not status:
                    reason = "no recognized flag"
        if not status:
            status = "unknown"
        d = value.get("detail")
        if isinstance(d, dict):
            detail, capped = _cap(d.get("summary") or d.get("message") or d.get("text"), max_chars)
            file = d.get("file") or d.get("path") or ""
            line = d.get("line")
        elif d is not None:
            detail, capped = _cap(d, max_chars)
        if not file:
            file = value.get("file") or value.get("path") or ""
        if line is None:
            line = value.get("line")
    if name in overrides and isinstance(overrides[name], bool):
        status, reason = ("pass" if overrides[name] else "fail"), "hand override"
    reason, r_cap = _cap(reason, max_chars)
    return {"gate": name, "status": status, "detail": detail, "reason": reason,
            "file": str(file or ""), "line": line, "capped": bool(capped or r_cap)}


def _score_mode(params: dict, max_rows: int, max_chars: int, agent_id: str) -> dict:
    op = str(params.get("op") or "run").strip().lower()
    res = _blank("score", op, agent_id)
    if op == "clear":
        return _finalize(res, "launch_decision/score: cleared")
    if op != "run":
        return _fail("score", op, agent_id, f"Unknown op: {op!r}.")

    raw = _decode_object(params.get("results_json"), "results_json")
    control = ("results", "gates", "required", "flag_overrides", "diff_stats")
    if any(k in raw for k in control):
        # Gate rows may be under "results" or inline at the top level beside
        # the control keys; both shapes consolidate to one results map.
        results = (_decode_object(raw["results"], "results") if "results" in raw
                   else {k: v for k, v in raw.items() if k not in control})
        flat = _decode_list(raw.get("gates"), "gates")
        overrides = _decode_object(raw.get("flag_overrides"), "flag_overrides")
        diff_stats = _decode_object(raw.get("diff_stats"), "diff_stats")
        required = [str(n) for n in _decode_list(raw.get("required"), "required")]
    else:
        results, flat, overrides, diff_stats, required = raw, [], {}, {}, []

    combined = {_cap(str(k).strip(), max_chars)[0]: v for k, v in results.items()
                if str(k).strip()}
    for item in flat:
        if not isinstance(item, dict) or not item.get("name"):
            raise ValueError("every gates[] row must be an object with a name")
        combined[_cap(str(item["name"]).strip(), max_chars)[0]] = item
    if not combined:
        raise ValueError("no gate results: pass results_json with gate rows")
    if not required:
        required = list(_REQUIRED_DEFAULT)
    required_set = set(required)

    rows = [_normalize_gate(n, v, overrides, max_chars) for n, v in combined.items()]
    present = {r["gate"] for r in rows}
    for name in required:
        if name not in present:
            rows.append(_normalize_gate(
                name, {"status": "unknown", "detail": "required gate not supplied"},
                overrides, max_chars))
    keep = [r for r in rows if r["gate"] in required_set]
    rest = [r for r in rows if r["gate"] not in required_set]
    selected = keep[:max_rows] + rest[:max(0, max_rows - len(keep[:max_rows]))]
    truncated = len(rows) > len(selected) or any(r["capped"] for r in rows)
    rows = selected
    rows.sort(key=lambda r: (_STATUS_RANK.get(r["status"], 1),
                             r["gate"] in required_set and 0 or 1, r["gate"]))

    passed = sum(1 for r in rows if r["status"] == "pass")
    failed = sum(1 for r in rows if r["status"] == "fail")
    unknown = sum(1 for r in rows if r["status"] == "unknown")
    blocking = [f"{r['gate']}: {r['reason']}" for r in rows
                if r["gate"] in required_set and r["status"] != "pass"][:max_rows]
    ready = not blocking
    score = f"{passed}/{len(rows)}"

    secret_ok = any(r["gate"] == "code_scan" and r["status"] == "pass" for r in rows)
    res["task_hint"] = _json_line({
        "text": diff_stats.get("diff_text") or diff_stats.get("text") or "",
        "secret_ok": secret_ok, "scope": diff_stats.get("scope") or "",
        "files": diff_stats.get("files", ""),
    }, max_chars * 3)
    if ready:
        res["notify_hint"] = _json_line({
            "command": "execute", "app_id": "git", "action": {
                "operation": "commit", "message": diff_stats.get("subject") or "chore: update",
                "confirm": True}}, max_chars * 3)
    else:
        res["notify_hint"] = _cap("not ready: " + ", ".join(blocking), max_chars * 2)[0]
    res.update({
        "ready": ready, "score": score, "blocking": blocking,
        "rows": [{k: r[k] for k in ("gate", "status", "detail", "reason")} for r in rows],
        "counts": {"gates": len(rows), "pass": passed, "fail": failed, "unknown": unknown},
        "next_hint": res["notify_hint"], "truncated": truncated,
    })
    return _finalize(res, f"launch_decision/score: gates={len(rows)} pass={passed} "
                          f"fail={failed} ready={str(ready).lower()}")


# ============================================================================
# join mode (folds launch_gate)
# ============================================================================
def _normalize_report(name: str, value, max_chars: int) -> dict:
    verdict, reason = "unknown", ""
    if isinstance(value, bool):
        verdict, reason = ("pass" if value else "block"), "boolean gate flag"
    elif isinstance(value, str):
        word = value.strip().lower()
        if word in _PASS_WORDS:
            verdict, reason = "pass", "explicit verdict"
        elif word in _WARN_WORDS:
            verdict, reason = "warn", "explicit verdict"
        elif word in _BLOCK_WORDS:
            verdict, reason = "block", "explicit verdict"
        elif word in _MISSING_WORDS:
            verdict, reason = "missing", "explicit verdict"
    elif isinstance(value, dict):
        word = str(value.get("verdict") or value.get("status") or "").strip().lower()
        if word in _PASS_WORDS or word in _WARN_WORDS or word in _BLOCK_WORDS or word in _MISSING_WORDS:
            verdict, reason = word if word in ("pass", "warn", "block", "missing") else (
                "pass" if word in _PASS_WORDS else "warn" if word in _WARN_WORDS
                else "block" if word in _BLOCK_WORDS else "missing"), "explicit verdict"
        elif any(str(value.get(k, "")).lower() in ("no-go", "nogo", "block")
                 for k in ("decision", "go")):
            verdict, reason = "block", "red decision"
        elif value.get("blocking") or value.get("failed") or value.get("unmet"):
            verdict, reason = "block", "blocking rows present"
        elif value.get("ready") is False or value.get("ok") is False or value.get("done") is False:
            verdict, reason = "block", "red flag"
        elif value.get("warnings") or value.get("warn"):
            verdict, reason = "warn", "warning rows present"
        elif value.get("ready") is True or value.get("ok") is True or value.get("done") is True:
            verdict, reason = "pass", "green flag"
        detail = value.get("detail") or value.get("reason") or value.get("message") or ""
        reason = reason or _clean_str(detail, max_chars)
    verdict = verdict if verdict in ("pass", "warn", "block", "missing") else "unknown"
    return {"report": name, "verdict": verdict, "reason": _clean_str(reason, max_chars)}


def _join_mode(params: dict, max_rows: int, max_chars: int,
               strict: bool, allow_conditional: bool, agent_id: str) -> dict:
    res = _blank("join", "run", agent_id)
    raw = _decode_object(params.get("reports_json"), "reports_json")
    if "reports" in raw or "required" in raw:
        reports = _decode_object(raw.get("reports"), "reports")
        required = [str(n) for n in _decode_list(raw.get("required"), "required")]
    else:
        reports, required = raw, []
    if not required:
        required = list(_JOIN_REQUIRED)

    provided = {_cap(str(k).strip(), max_chars)[0]: v for k, v in reports.items()
                if str(k).strip()}
    if not provided:
        raise ValueError("no upstream reports: pass reports_json with report rows")
    normalized = [_normalize_report(n, v, max_chars) for n, v in provided.items()][:max_rows]
    truncated = len(provided) > len(normalized)
    by_name = {r["report"]: r for r in normalized}

    missing = [name for name in required if name not in by_name][:max_rows]
    blocking = [f"{r['report']}: {r['reason']}" for r in normalized
                if r["verdict"] == "block"][:max_rows]
    warnings = [f"{r['report']}: {r['reason']}" for r in normalized
                if r["verdict"] in ("warn", "unknown")][:max_rows]
    if strict:
        blocking += [f"{name}: required report missing" for name in missing]

    if blocking:
        verdict = "no-go"
    elif warnings:
        verdict = "conditional" if allow_conditional else "no-go"
    else:
        verdict = "go"

    res["verdict"] = verdict
    res["rows"] = normalized
    res["blocking"] = blocking
    res["warnings"] = warnings
    res["missing"] = missing
    res["counts"] = {
        "reports": len(normalized),
        "pass": sum(1 for r in normalized if r["verdict"] == "pass"),
        "warn": sum(1 for r in normalized if r["verdict"] == "warn"),
        "block": sum(1 for r in normalized if r["verdict"] == "block"),
        "missing": len(missing),
    }
    res["score"] = f"{res['counts']['pass']}/{len(normalized)}"
    if verdict == "go":
        # Ready-to-paste workflow action: the built-in recipe fans out one tab
        # per stage in the simulator (a human can step through every stage).
        res["workflow_hint"] = _json_line({
            "recipe": "search_read_edit_test", "query": "launch decision go",
        }, max_chars)
        res["next_hint"] = res["workflow_hint"]
    elif verdict == "conditional":
        res["next_hint"] = _cap("conditional go — resolve warnings before launch: "
                                + ", ".join(warnings), max_chars * 2)[0]
    else:
        owner = (blocking[0].split(":", 1)[0] if blocking else (missing[0] if missing else "upstream"))
        res["next_hint"] = _json_line({
            "app_id": owner, "params": {"op": "fix", "reason": "blocking launch verdict"},
        }, max_chars)
    res["truncated"] = truncated or bool(missing and len(missing) == max_rows)
    return _finalize(res, f"launch_decision/join: verdict={verdict} "
                          f"blocking={len(blocking)} warnings={len(warnings)}")


# ============================================================================
# interface + handler
# ============================================================================
def generate_launch_decision_interface(params: dict, tab_label: Optional[str] = None,
                                        result: Optional[dict] = None) -> str:
    if result is None:
        result = tab_result(params)
    res = result if isinstance(result, dict) else {}
    mode = _clean_str(res.get("mode") or params.get("mode"), 24) or "outcome"

    def success_lines(r: dict):
        lines = [f"  Mode: {mode}"]
        if r.get("verdict"):
            lines.append(f"  Verdict: {r['verdict']}")
        else:
            lines.append(f"  Done: {'yes' if r.get('done') else 'no'}  "
                         f"Ready: {'yes' if r.get('ready') else 'no'}  "
                         f"Score: {r.get('score', '0/0')}")
        for row in r.get("rows", [])[:12]:
            if not isinstance(row, dict):
                continue
            key = row.get("gate") or row.get("id") or row.get("report") or "?"
            status = row.get("status") or row.get("verdict") or "?"
            mark = _MARKS.get(status, "?")
            lines.append(f"  {mark} {key} — {row.get('reason', status)}")
        if r.get("blocking"):
            lines.append(f"  Blocking: {', '.join(str(b) for b in r['blocking'][:4])}")
        if r.get("warnings"):
            lines.append(f"  Warnings: {', '.join(str(w) for w in r['warnings'][:4])}")
        if r.get("missing"):
            lines.append(f"  Missing: {', '.join(str(m) for m in r['missing'][:4])}")
        nxt = r.get("workflow_hint") or r.get("next_hint")
        if nxt:
            lines.append(f"  Next: {str(nxt)[:180]}")
        if r.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        _APP_ID, tab_label, [],
        res if res else None, success_lines,
        'Not executed yet. Execute with {"mode":"outcome","goal_json":'
        '{"text":"...","criteria":[{"id":"c1","check":'
        '{"source":"s1","field":"ok","op":"eq","value":true}}],'
        '"observations":{"s1":{"ok":true}}}}',
    )
    out, _, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=_INTERFACE_CHARS)
    return out


def _field(rec, name: str, default=None):
    if isinstance(rec, dict):
        return rec.get(name, default)
    try:
        if name in rec.keys():
            return rec[name]
    except Exception:
        pass
    return getattr(rec, name, default)


def _load_tab_state(params: dict, handler=None) -> dict:
    """Read this tab's stored state when state_json was not supplied."""
    agent_id = _clean_str(params.get("agent_id"), 64)
    tab_label = params.get("_tab_label") or params.get("tab_label")
    ctx = getattr(handler, "ctx", None) if handler is not None else None
    if not agent_id or ctx is None:
        return _seed_state("")
    # Issue #196: use the sanctioned context accessor. The old raw query
    # selected only tab_label/params yet filtered on app_id, so every row was
    # skipped; list_open_tabs returns app_id and makes the filter meaningful.
    try:
        records = ctx.list_open_tabs(agent_id, max_tabs=20) or []
    except Exception:
        records = []
    for rec in records:
        if _field(rec, "app_id") != _APP_ID:
            continue
        if tab_label and _field(rec, "tab_label") != tab_label:
            continue
        stored = _decode_object(_field(rec, "params"), "stored params")
        raw = stored.get("state_json") or (stored.get("result") or {}).get("state_json")
        if isinstance(raw, (dict, str)) and raw:
            return _seed_state(raw)
        break
    return _seed_state("")


class LaunchDecisionHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_launch_decision_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        mode = str(params.get("mode") or "outcome").strip().lower()
        op = str(params.get("op") or "run").strip().lower()
        agent_id = _clean_str(params.get("agent_id"), 64)
        if mode not in _MODES:
            return _fail(mode, op, agent_id, f"Unknown mode: {mode!r}.")
        max_rows = _clamp_int(params.get("max_rows"), _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS)
        max_chars = _clamp_int(params.get("max_chars"), _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
        # Per-agent config supplies defaults; an explicit call value still wins.
        cfg = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        if params.get("max_rows") is None:
            max_rows = _clamp_int(cfg.get("max_rows"), _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS)
        if params.get("max_chars") is None:
            max_chars = _clamp_int(cfg.get("max_chars"), _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        try:
            if mode == "outcome":
                raw_state = params.get("state_json")
                state = (_seed_state(raw_state) if isinstance(raw_state, (dict, str)) and raw_state
                         else _load_tab_state(params, self))
                res = _outcome(params, state, op, max_rows, max_chars,
                               str(params.get("on_unmet") or "replan").strip().lower(), agent_id)
            elif mode == "score":
                res = _score_mode(params, max_rows, max_chars, agent_id)
            else:
                res = _join_mode(
                    params, max_rows, max_chars,
                    params.get("strict", True) is not False,
                    params.get("allow_conditional", True) is not False,
                    agent_id,
                )
        except Exception as e:
            res = _fail(mode, op, agent_id, str(e))

        if tab_label and res.get("success"):
            stored = {k: v for k, v in res.items() if not k.startswith("_")}
            stored.pop("state_json", None)
            result_state = res.get("state_json", "")
            update = {"app_id": _APP_ID, "tab_label": tab_label,
                      "params": {"result": stored, "agent_id": agent_id}}
            if result_state:
                update["params"]["state_json"] = result_state
            res["_update_tabs"] = [update]
        return res

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return action_summary(result, _APP_ID, f"{_APP_ID}: {result.get('mode', '?')} ran")
