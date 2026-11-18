"""Per-agent tab-state final outcome verifier for composed runs (media dept).

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
`set` a goal with explicit acceptance criteria using the branch_gate condition
vocabulary (eq/ne/contains/gt/lt/exists) plus non_empty/count_at_least;
`capture` named observation snapshots (explicit JSON only, no live-tab I/O);
`eval` resolves each criterion's source.field into met/unmet/unknown with a
reason, emits counts, a done flag, a score, a compact report, unmet ids and a
ready-to-paste next_hint chosen by on_unmet. Goals + observations live in an
explicit tab-authoritative state echoed back to this tab (issue #115: no module
global). Read-only on every other tab. No I/O, no execution.
"""
from __future__ import annotations

import json
import time
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_text, truncate_lines
from core.app.app_manager import AppHandler

_DEFAULT_MAX_CRITERIA = 20
_HARD_MAX_CRITERIA = 40
_DEFAULT_MAX_ROWS = 20
_HARD_MAX_ROWS = 50
_DEFAULT_MAX_CHARS = 300
_HARD_MAX_CHARS = 1000
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_INTERFACE_LINES = 50
_MAX_FIELD_DEPTH = 12
_MAX_CRITERIA_CHARS = 20000
_VALID_OPS = frozenset({"eq", "ne", "contains", "gt", "lt", "exists", "non_empty", "count_at_least"})
_VALID_UNMET = ("replan", "resume", "refine_question", "report")
_MARKS = {"met": "✓", "unmet": "✗", "unknown": "?"}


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
    text, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text.strip()


def _json_line(obj, max_chars: int) -> str:
    try:
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        text = str(obj)
    text, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text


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


def _capped_value(value, max_chars: int):
    """Return (JSON-safe char-capped scalar, was_truncated)."""
    if value is None or isinstance(value, bool):
        return value, False
    if isinstance(value, (int, float)):
        if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
            return _clean_str(str(value), max_chars), True
        return value, False
    if isinstance(value, str):
        out, was, _ = truncate_text(value, max_chars=max_chars, marker="...")
        return out, was or out != value
    try:
        full = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        full = str(value)
    out, was, _ = truncate_text(full, max_chars=max_chars, marker="...")
    return out, was


def _norm_scalar(value):
    """Normalize a scalar for eq/ne comparison (NaN/inf guarded)."""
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


def _dotted(obj, path: str):
    """Return (found, value) for a dotted a.b.0.c path into dict/list data."""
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


def _seed_goal_state(value):
    parsed = _parse_obj(value) or {}
    goals = parsed.get("goals") if isinstance(parsed.get("goals"), dict) else {}
    current = _clean_str(parsed.get("current"), 80)
    return {"goals": dict(goals), "current": current}


def _state_str(state) -> str:
    return _json_line(state, 12000)


def _clean_criterion(raw, max_chars: int):
    """Return (criterion, error)."""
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
            return None, f"Criterion '{cid}' needs a non-negative integer 'value' for count_at_least."
    capped, _ = _capped_value(expected, max_chars)
    return {
        "id": cid,
        "label": label,
        "check": {"source": source, "field": field, "op": op, "value": capped},
    }, None


def _eval_condition(op: str, observed, expected, max_chars: int):
    """Return (status, reason) for a bound observation."""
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
        sym = ">" if op == "gt" else "<"
        return (("met", f"{a} {sym} {b}") if ok else ("unmet", f"{a} !{sym}= {b}"))
    return "unknown", f"unhandled condition {op}"


def execute_goal_gate(
    *,
    goal_state=None,
    observations_state=None,
    op="eval",
    goal=None,
    observations=None,
    context=None,
    on_unmet="replan",
    name="",
    max_criteria=_DEFAULT_MAX_CRITERIA,
    max_rows=_DEFAULT_MAX_ROWS,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=_DEFAULT_TIMEOUT,
    agent_id="",
) -> dict:
    max_criteria = _clamp_int(max_criteria, _DEFAULT_MAX_CRITERIA, 1, _HARD_MAX_CRITERIA)
    max_rows = _clamp_int(max_rows, _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    name = _clean_str(name, 80)
    agent_id = _clean_str(agent_id, 64)
    truncated = False
    deadline = time.monotonic() + timeout_seconds

    state = _seed_goal_state(goal_state)
    obs = _parse_obj(observations_state) or {}
    ctx = _parse_obj(context) or {}

    def done(ok, err="", *, current=None, rows=None, report="", unmet=None,
             next_hint="", goals=None, counts=(0, 0, 0, 0), score="", detail=None):
        cur = current if isinstance(current, dict) else {}
        met, unmet_n, unknown_n, crit_n = counts
        result = {
            "success": ok,
            "op": op,
            "has_goal": bool(cur.get("criteria")),
            "goal_id": _clean_str(cur.get("id"), 80),
            "goal_text": _clean_str(cur.get("text"), max_chars),
            "criteria_count": crit_n,
            "met_count": met,
            "unmet_count": unmet_n,
            "unknown_count": unknown_n,
            "done": bool(ok and crit_n > 0 and met == crit_n and unmet_n == 0 and unknown_n == 0),
            "score": score or f"{met}/{crit_n}",
            "rows": rows or [],
            "report": report,
            "unmet": unmet or [],
            "next_hint": next_hint,
            "goals": goals or [],
            "detail": detail or {},
            "truncated": truncated,
            "error": err,
            "agent_id": agent_id,
            "goal_state": _state_str(state),
            "observations_state": _state_str(obs),
            "past_action_summary": (
                f"goal_gate: {op} done={bool(ok and crit_n > 0 and met == crit_n)} "
                f"score={met}/{crit_n} unmet={unmet_n} goal={_clean_str(cur.get('id'), 80)}"
            ) if ok else f"goal_gate failed: {err}",
        }
        return result

    if op not in ("set", "capture", "eval", "list", "get", "clear"):
        return done(False, f"Unknown op: {op!r}.")
    if on_unmet not in _VALID_UNMET:
        # Validate before any state mutation so a bad action is a clean error.
        return done(False, f"Unknown on_unmet value: {on_unmet!r}.")

    def current_goal():
        gid = state.get("current") or ""
        if gid and gid in state["goals"]:
            return state["goals"][gid]
        return {}

    def merge_goal(raw):
        """Upsert a goal; return (goal, error)."""
        nonlocal truncated
        parsed = _parse_obj(raw)
        if parsed is None:
            return None, "goal must be a JSON object with 'text' and 'criteria'."
        text = _clean_str(parsed.get("text"), 1000)
        if not text:
            return None, "goal requires a non-empty 'text'."
        raw_criteria = parsed.get("criteria")
        if not isinstance(raw_criteria, list) or not raw_criteria:
            return None, "goal requires a non-empty 'criteria' list."
        gid = _clean_str(parsed.get("id"), 80) or (
            "goal" + str(len(state["goals"]) + 1)
        )
        criteria = []
        for item in raw_criteria[:max_criteria]:
            if time.monotonic() > deadline:
                truncated = True
                break
            crit, err = _clean_criterion(item, max_chars)
            if err:
                return None, err
            criteria.append(crit)
        if len(raw_criteria) > max_criteria:
            truncated = True
        if not criteria:
            return None, "goal has no valid criteria."
        goal = {"id": gid, "text": text, "criteria": criteria}
        state["goals"][gid] = goal
        state["current"] = gid
        return goal, None

    if op == "clear":
        target = name or state.get("current") or ""
        if target and target in state["goals"]:
            state["goals"].pop(target, None)
            if state.get("current") == target:
                state["current"] = next(iter(state["goals"]), "")
        elif not target:
            state = {"goals": {}, "current": ""}
            obs = {}
        elif target:
            return done(False, f"Unknown goal: {target}.")
        return done(True, current=current_goal())

    if op == "list":
        goals = []
        for gid, g in list(state["goals"].items())[:max_rows]:
            if not isinstance(g, dict):
                continue
            goals.append({
                "id": gid,
                "text": _clean_str(g.get("text"), max_chars),
                "criteria_count": len(g.get("criteria", [])),
            })
        if len(state["goals"]) > len(goals):
            truncated = True
        return done(True, current=current_goal(), goals=goals)

    if op == "get":
        target = name or state.get("current") or ""
        if not target or target not in state["goals"]:
            return done(False, f"Unknown goal: {target}.")
        g = state["goals"][target]
        return done(True, current=g, detail=g)

    if op == "set":
        if goal is None:
            return done(False, "op=set requires a 'goal' object.")
        g, err = merge_goal(goal)
        if err:
            return done(False, err)
        return done(True, current=g, counts=(0, 0, 0, len(g["criteria"])))

    if op == "capture":
        incoming = _parse_obj(observations)
        if incoming is None:
            return done(False, "op=capture requires 'observations' as a JSON object.")
        for source, payload in list(incoming.items())[:max_rows]:
            obs[_clean_str(source, 80)] = payload
        if len(incoming) > max_rows:
            truncated = True
        return done(True, current=current_goal(), unmet=[])

    # op == "eval"
    if goal is not None:
        g, err = merge_goal(goal)
        if err:
            return done(False, err)
    cur = current_goal()
    if not cur or not cur.get("criteria"):
        return done(False, "No goal with criteria is set (use op=set or pass 'goal').")
    incoming = _parse_obj(observations)
    if incoming is None:
        return done(False, "'observations' must be a JSON object when supplied.")
    for source, payload in list(incoming.items())[:max_rows]:
        obs[_clean_str(source, 80)] = payload
        if len(incoming) > max_rows:
            truncated = True

    rows = []
    met = unmet_n = unknown_n = 0
    unmet_ids = []
    report_lines = []
    for crit in cur["criteria"][:max_criteria]:
        if time.monotonic() > deadline:
            truncated = True
            break
        check = crit["check"]
        source = check["source"]
        field = check["field"]
        condition = check["op"]
        expected = check["value"]
        status = "unknown"
        reason = ""
        observed = None
        found = False
        if source:
            snapshot = obs.get(source)
            if not isinstance(snapshot, dict):
                reason = f"no observation for {source}"
            elif field:
                found, observed = _dotted(snapshot, field)
                if not found:
                    if condition == "exists":
                        status, reason = "unmet", f"field '{field}' absent in {source}"
                    else:
                        reason = f"no field '{field}' in observation {source}"
                else:
                    found = True
            else:
                found, observed = True, snapshot
        else:
            found, observed = _dotted(ctx, field)
            if not found:
                if condition == "exists":
                    status, reason = "unmet", f"field '{field}' absent in context"
                else:
                    reason = f"no context field '{field}'"
        if found and status == "unknown":
            status, reason = _eval_condition(condition, observed, expected, max_chars)
        observed_text, was = _capped_value(observed, max_chars)
        truncated = truncated or was
        expected_text, was = _capped_value(expected, max_chars)
        truncated = truncated or was
        rows.append({
            "id": crit["id"],
            "label": crit["label"],
            "status": status,
            "observed": observed_text,
            "expected": expected_text,
            "reason": _clean_str(reason, max_chars),
        })
        if status == "met":
            met += 1
        elif status == "unmet":
            unmet_n += 1
            unmet_ids.append(crit["id"])
        else:
            unknown_n += 1
            unmet_ids.append(crit["id"])
        report_lines.append(
            f"{_MARKS.get(status, '?')} {crit['id']} {crit['label']} — {_clean_str(reason, max_chars)}"
        )

    if len(cur["criteria"]) > len(rows):
        truncated = True
    if len(rows) > max_rows:
        truncated = True
        rows = rows[:max_rows]
        report_lines = report_lines[:max_rows]

    crit_n = len(cur["criteria"][:max_criteria])
    score = f"{met}/{crit_n}"
    done_flag = crit_n > 0 and met == crit_n and unmet_n == 0 and unknown_n == 0
    text = _clean_str(cur.get("text"), max_chars)
    header = f'Goal "{text}": {score} — {"DONE" if done_flag else "INCOMPLETE"}'
    report = header + "\n" + "\n".join(report_lines)
    report, was, _ = truncate_text(report, max_chars=max_chars * max_rows, marker="...")
    truncated = truncated or was

    if done_flag:
        next_hint = "goal met — stop here and hand off the current result."
    elif on_unmet == "resume":
        next_hint = _json_line({"app_id": "run_checkpoint", "params": {
            "op": "resume", "goal_id": cur.get("id", "")}}, max_chars)
    elif on_unmet == "refine_question":
        next_hint = _json_line({"app_id": "query_planner", "params": {
            "op": "add_query", "query": text}}, max_chars)
    elif on_unmet == "report":
        next_hint = _json_line({"app_id": "notify", "params": {
            "op": "send", "message": header}}, max_chars)
    else:
        next_hint = _json_line({"app_id": "plan_dryrun", "params": {
            "issues": unmet_ids[:max_rows], "goal_id": cur.get("id", "")}}, max_chars)

    return done(True, current=cur, rows=rows, report=report,
                unmet=unmet_ids[:max_rows], next_hint=next_hint,
                counts=(met, unmet_n, unknown_n, crit_n), score=score)


def generate_goal_gate_interface(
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
    if params.get("name") or res.get("name"):
        request_lines.append(f"  Name: {_clean_str(params.get('name') or res.get('name'), 80)}")

    def success_lines(r: dict):
        lines = [
            f"  Goal: {_clean_str(r.get('goal_text'), 240)}  "
            f"Score: {r.get('score')}  Done: {'yes' if r.get('done') else 'no'}",
        ]
        for row in r.get("rows", [])[:20]:
            if not isinstance(row, dict):
                continue
            mark = _MARKS.get(row.get("status"), "?")
            lines.append(f"  {mark} {row.get('id')} — {row.get('reason')}")
        if r.get("goals"):
            lines.append(f"  Goals: {len(r['goals'])}")
        if r.get("next_hint"):
            lines.append(f"  Next: {r['next_hint']}")
        if r.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "goal_gate",
        tab_label,
        request_lines,
        res if res else None,
        success_lines,
        'Not executed yet. Run execute with {"op":"set","goal":{"text":"...","criteria":[{"id":"c1","check":{"source":"s1","field":"ok","op":"eq","value":true}}]}}',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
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


class GoalGateHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_goal_gate_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        if not config and agent_id and ctx is not None:
            try:
                config = ctx.get_app_config(agent_id, "goal_gate") or {}
            except Exception:
                config = {}

        goal_state = params.get("goal_state")
        if not isinstance(goal_state, (dict, str)):
            goal_state = None
        observations_state = params.get("observations_state")
        if not isinstance(observations_state, (dict, str)):
            observations_state = None

        live_goal = live_obs = None
        if not goal_state or not observations_state:
            mgr = getattr(ctx, "_agent_app_mgr", None)
            svc = getattr(mgr, "_svc", None)
            query = getattr(svc, "query", None)
            records = []
            if callable(query):
                try:
                    records = query(
                        "SELECT app_id, tab_label, params FROM agent_open_apps "
                        "WHERE agent_id = ? AND app_id = 'goal_gate' ORDER BY opened_at LIMIT 20",
                        (agent_id,),
                    ) or []
                except Exception:
                    records = []
            if not records:
                finder = getattr(mgr, "list_open_apps", None)
                if callable(finder):
                    try:
                        records = finder(agent_id) or []
                    except Exception:
                        records = []
            for rec in records:
                if _field(rec, "app_id") != "goal_gate":
                    continue
                if tab_label and _field(rec, "tab_label") != tab_label:
                    continue
                stored = _parse_obj(_field(rec, "params")) or {}
                if not goal_state and isinstance(stored.get("goal_state"), (dict, str)):
                    live_goal = stored["goal_state"]
                if not observations_state and isinstance(stored.get("observations_state"), (dict, str)):
                    live_obs = stored["observations_state"]
                break

        result = execute_goal_gate(
            goal_state=goal_state if goal_state is not None else live_goal,
            observations_state=observations_state if observations_state is not None else live_obs,
            op=params.get("op", "eval") or "eval",
            goal=params.get("goal"),
            observations=params.get("observations"),
            context=params.get("context"),
            on_unmet=params.get("on_unmet", config.get("on_unmet", "replan")),
            name=params.get("name", "") or "",
            max_criteria=params.get("max_criteria", config.get("max_criteria", _DEFAULT_MAX_CRITERIA)),
            max_rows=params.get("max_rows", config.get("max_rows", _DEFAULT_MAX_ROWS)),
            max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=agent_id,
        )
        if tab_label and result.get("success"):
            stored = {
                k: v for k, v in result.items()
                if not k.startswith("_") and k not in ("goal_state", "observations_state", "detail")
            }
            result["_update_tabs"] = [{
                "app_id": "goal_gate",
                "tab_label": tab_label,
                "params": {
                    "result": stored,
                    "goal_state": result.get("goal_state", ""),
                    "observations_state": result.get("observations_state", ""),
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "goal_gate ran"
        return f"goal_gate failed: {result.get('error', 'unknown error')}"
