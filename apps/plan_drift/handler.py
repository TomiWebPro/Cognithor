"""Per-agent plan-vs-actual adherence auditor for composed runs.

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
`set_plan` / `set_actual` store named step lists, `analyze` aligns them by label
into matched/out_of_order/skipped/added rows with an adherence score, a drifted
flag, a first divergence and a ready-to-paste handoff. The pair registry lives
in an explicit `state_json` param echoed to this tab via `_update_tabs` — the tab
is the single source of truth (issue #115), so no process-global dict is used.
It only aligns supplied lists and emits params — it never opens, runs or mutates
another tab; no network/filesystem/shell I/O.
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
_HARD_MAX_CHARS = 500
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_INTERFACE_LINES = 50
_VALID_OPS = ("set_plan", "set_actual", "analyze", "list", "clear")
_VERDICTS = ("matched", "out_of_order", "skipped", "added")
_REORDER_REASON = "actual step ran earlier than its plan position"
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _parse_int(value):
    """Return an int for a parseable cap value, else None (=> clean error)."""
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


def _decode_side(raw):
    """Decode one side: native list, {steps:[...]}, or a JSON string of either.

    Returns a list, or None when the input is malformed. Empty input -> [].
    """
    if raw is None or raw == "" or raw == []:
        return []
    if isinstance(raw, dict):
        if "steps" in raw and isinstance(raw["steps"], list):
            return list(raw["steps"])
        return [] if not raw else None
    if isinstance(raw, list):
        return list(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return _decode_side(parsed)
    return None


def _parse_str_list(raw):
    """Decode a JSON list of strings (or a native list), or None when malformed."""
    if raw is None or raw == "":
        return []
    if isinstance(raw, list):
        return list(raw)
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return list(parsed) if isinstance(parsed, list) else None
    return None


def _normalize(steps, max_steps: int, ignore, match_mode: str):
    """Return (normalized_steps, truncated). Positions are 1-based after filtering."""
    ignore_keys = {_clean_str(x, 80).lower() for x in ignore if _clean_str(x, 80)}
    out = []
    truncated = False
    for index, step in enumerate(steps):
        if not isinstance(step, dict):
            truncated = True
            continue
        label = _clean_str(step.get("label") or step.get("step"), 80)
        if not label or label.lower() in ignore_keys:
            continue
        if len(out) >= max_steps:
            truncated = True
            break
        app_id = _clean_str(step.get("app_id"), 64)
        status = _clean_str(step.get("status"), 32)
        turn = step.get("turn")
        try:
            turn = int(turn) if turn is not None and not isinstance(turn, bool) else None
        except (TypeError, ValueError):
            turn = None
        out.append({
            "label": label,
            "app_id": app_id,
            "status": status,
            "turn": turn,
        })
    return out, truncated


def _key_of(step, match_mode: str):
    label = _clean_str(step.get("label"), 80).lower()
    if match_mode == "app_and_label":
        return (_clean_str(step.get("app_id"), 64).lower(), label)
    return label


def _seed_state(value) -> dict:
    """Parse a state seed/transplant into {name:{plan:[...],actual:[...]}}."""
    if isinstance(value, str):
        if not value.strip():
            return {}
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return {}
    if isinstance(value, dict):
        if "pairs" in value and isinstance(value["pairs"], dict):
            value = value["pairs"]
    if not isinstance(value, dict):
        return {}
    out = {}
    for key, spec in value.items():
        name = _clean_str(key, 64)
        if not name or not isinstance(spec, dict):
            continue
        plan = spec.get("plan") or []
        actual = spec.get("actual") or []
        out[name] = {
            "plan": [s for s in plan if isinstance(s, dict)][:_HARD_MAX_STEPS],
            "actual": [s for s in actual if isinstance(s, dict)][:_HARD_MAX_STEPS],
        }
    return out


def _state_str(state: dict) -> str:
    return _json_line(state, 16000)


def _align(plan, actual, match_mode: str, count_reorder: bool,
           max_rows: int, max_chars: int, deadline: float):
    """Deterministic plan-order alignment. Returns an analysis dict."""
    used = set()
    last_matched_pos = 0
    counts = {v: 0 for v in _VERDICTS}
    rows = []
    skipped = []
    added = []
    truncated = False

    for pidx, pstep in enumerate(plan, 1):
        if time.monotonic() > deadline:
            truncated = True
            break
        key = _key_of(pstep, match_mode)
        found = None
        for aidx, astep in enumerate(actual, 1):
            if aidx in used:
                continue
            if _key_of(astep, match_mode) == key:
                found = (aidx, astep)
                break
        if found is None:
            verdict, reason, aidx, app = "skipped", "no matching actual step", None, pstep.get("app_id", "")
            counts["skipped"] += 1
            skipped.append(_clean_str(pstep.get("label"), 80))
        else:
            aidx, astep = found
            used.add(aidx)
            app = astep.get("app_id") or pstep.get("app_id") or ""
            if aidx >= last_matched_pos:
                verdict, reason = "matched", "in order"
                last_matched_pos = aidx
                counts["matched"] += 1
            else:
                verdict, reason = "out_of_order", _REORDER_REASON
                counts["out_of_order"] += 1
        rows.append({
            "label": _clean_str(pstep.get("label"), 80),
            "planned_index": pidx,
            "actual_index": aidx,
            "app": _clean_str(app, 64),
            "verdict": verdict,
            "reason": _clean_str(reason, max_chars),
        })

    for aidx, astep in enumerate(actual, 1):
        if time.monotonic() > deadline:
            truncated = True
            break
        if aidx in used:
            continue
        counts["added"] += 1
        added.append(_clean_str(astep.get("label"), 80))
        rows.append({
            "label": _clean_str(astep.get("label"), 80),
            "planned_index": None,
            "actual_index": aidx,
            "app": _clean_str(astep.get("app_id"), 64),
            "verdict": "added",
            "reason": _clean_str("no matching planned step", max_chars),
        })

    if not count_reorder:
        for row in rows:
            if row["verdict"] == "out_of_order":
                row["verdict"] = "matched"
                row["reason"] = _clean_str("order change ignored (count_reorder=false)", max_chars)
        counts["matched"] += counts["out_of_order"]
        counts["out_of_order"] = 0

    first_divergence = None
    for row in rows:
        if row["verdict"] != "matched":
            first_divergence = {
                "label": row["label"],
                "verdict": row["verdict"],
                "reason": row["reason"],
            }
            break

    if len(rows) > max_rows:
        rows = rows[:max_rows]
        truncated = True
    if len(skipped) > max_rows:
        skipped = skipped[:max_rows]
        truncated = True
    if len(added) > max_rows:
        added = added[:max_rows]
        truncated = True

    planned = len(plan)
    actual_n = len(actual)
    adherence = round(counts["matched"] / max(1, planned), 4)
    drifted = bool(counts["skipped"] or counts["added"] or counts["out_of_order"])
    return {
        "rows": rows,
        "counts": {
            "matched": counts["matched"],
            "out_of_order": counts["out_of_order"],
            "skipped": counts["skipped"],
            "added": counts["added"],
            "planned": planned,
            "actual": actual_n,
        },
        "adherence": adherence,
        "drifted": drifted,
        "first_divergence": first_divergence,
        "skipped": skipped,
        "added": added,
        "truncated": truncated,
    }


def _handoff(drifted: bool, name: str, analysis: dict, plan, actual, max_chars: int) -> str:
    """Build a bounded, ready-to-paste handoff string for the next app."""
    c = max(120, min(max_chars * 3, 800))
    hint = analysis["first_divergence"] or {}
    label = _clean_str(hint.get("label"), 80)
    if drifted:
        branch = {
            "op": "eval", "name": "plan_drift_divergence",
            "context": {
                "label": label,
                "verdict": hint.get("verdict", ""),
                "skipped": analysis["counts"]["skipped"],
                "added": analysis["counts"]["added"],
                "drifted": True,
            },
        }
        recovery = {
            "op": "decide", "step": {"label": label, "app_id": "", "error": "plan_drift"},
            "attempt": 1, "pair": name,
        }
        checkpoint = {
            "op": "resume", "name": name,
            "steps": [s.get("label") for s in plan[:10]],
        }
        audit = {"op": "audit", "tabs": ["plan_drift", "run_log", "goal_gate"]}
        return "\n".join([
            f"branch_gate.eval {_json_line(branch, c)}",
            f"failure_recovery {_json_line(recovery, c)}",
            f"run_checkpoint {_json_line(checkpoint, c)}",
            f"context_audit {_json_line(audit, c)}",
        ])
    observations = [
        {"label": s.get("label"), "status": s.get("status", ""), "turn": s.get("turn")}
        for s in actual[:10]
    ]
    capture = {
        "op": "capture", "name": "plan_drift_ok",
        "values": {"pair": name, "adherence": analysis["adherence"], "observations": observations},
    }
    audit = {"op": "audit", "tabs": ["plan_drift", "goal_gate"]}
    return "\n".join([
        f"goal_gate.capture {_json_line(capture, c)}",
        f"context_audit {_json_line(audit, c)}",
    ])


def execute_plan_drift(
    *,
    state_json=None,
    op="analyze",
    name="default",
    plan_json=None,
    actual_json=None,
    match_mode="label",
    count_reorder=True,
    ignore_labels=None,
    max_steps=_DEFAULT_MAX_STEPS,
    max_rows=_DEFAULT_MAX_ROWS,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=_DEFAULT_TIMEOUT,
    agent_id="",
) -> dict:
    agent_id = _clean_str(agent_id, 64)
    state = _seed_state(state_json) if state_json else {}
    truncated = False

    def done(ok, err="", *, analysis=None, pair=None, pairs=None):
        analysis = analysis or {}
        return {
            "success": ok,
            "op": op,
            "name": name,
            "rows": analysis.get("rows", []),
            "counts": analysis.get("counts", {v: 0 for v in _VERDICTS} | {"planned": 0, "actual": 0}),
            "adherence": analysis.get("adherence", 0.0),
            "drifted": analysis.get("drifted", False),
            "first_divergence": analysis.get("first_divergence"),
            "skipped": analysis.get("skipped", []),
            "added": analysis.get("added", []),
            "next_action": analysis.get("next_action", ""),
            "pairs": pairs or [],
            "pair": pair or {},
            "truncated": truncated or analysis.get("truncated", False),
            "error": err,
            "agent_id": agent_id,
            "state_json": _state_str(state),
            "past_action_summary": (
                f"plan_drift: {op} -> adherence={analysis.get('adherence', 0.0)} "
                f"skipped={len(analysis.get('skipped', []))} added={len(analysis.get('added', []))} "
                f"drifted={analysis.get('drifted', False)}"
            ) if ok else f"plan_drift failed: {err}",
        }

    # Clean validation errors on bad op / caps / match_mode (never crash).
    op = op if isinstance(op, str) else ""
    if op not in _VALID_OPS:
        return done(False, f"Invalid op {op!r}; expected one of {list(_VALID_OPS)}.")
    parsed_caps = {}
    for key, value, default in (
        ("max_steps", max_steps, _DEFAULT_MAX_STEPS),
        ("max_rows", max_rows, _DEFAULT_MAX_ROWS),
        ("max_chars", max_chars, _DEFAULT_MAX_CHARS),
        ("timeout_seconds", timeout_seconds, _DEFAULT_TIMEOUT),
    ):
        parsed = _parse_int(value)
        if parsed is None:
            return done(False, f"{key} must be an integer.")
        parsed_caps[key] = parsed
    max_steps = _clamp_int(parsed_caps["max_steps"], _DEFAULT_MAX_STEPS, 1, _HARD_MAX_STEPS)
    max_rows = _clamp_int(parsed_caps["max_rows"], _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS)
    max_chars = _clamp_int(parsed_caps["max_chars"], _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(parsed_caps["timeout_seconds"], _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    if match_mode not in ("label", "app_and_label"):
        return done(False, f"Invalid match_mode {match_mode!r}; expected 'label' or 'app_and_label'.")
    name = _clean_str(name, 64) or "default"
    count_reorder = _to_bool(count_reorder, True)
    deadline = time.monotonic() + timeout_seconds

    if op == "clear":
        if name in state:
            state.pop(name, None)
        elif name == "default":
            state = {}
        return done(True)

    if op == "list":
        pairs = []
        for pname, pair in list(state.items())[:max_rows]:
            pairs.append({
                "name": pname,
                "planned": len(pair.get("plan", [])),
                "actual": len(pair.get("actual", [])),
            })
        truncated = truncated or len(state) > len(pairs)
        return done(True, pairs=pairs)

    ignore = _parse_str_list(ignore_labels)
    if ignore is None:
        return done(False, "ignore_labels must be a JSON list of labels.")

    if op in ("set_plan", "set_actual"):
        raw = plan_json if op == "set_plan" else actual_json
        side = "plan" if op == "set_plan" else "actual"
        decoded = _decode_side(raw)
        if decoded is None:
            return done(False, f"{side} must be a list of steps or a JSON string of a list.")
        normalized, tr = _normalize(decoded, max_steps, ignore, match_mode)
        truncated = truncated or tr
        pair = state.get(name, {"plan": [], "actual": []})
        pair[side] = normalized
        state[name] = pair
        return done(True, pair={"plan": len(pair.get("plan", [])), "actual": len(pair.get("actual", []))})

    # op == "analyze"
    if plan_json not in (None, "", [], {}):
        decoded_plan = _decode_side(plan_json)
        if decoded_plan is None:
            return done(False, "plan_json must be a list of steps or a JSON string of a list.")
        plan, tr = _normalize(decoded_plan, max_steps, ignore, match_mode)
        truncated = truncated or tr
    else:
        pair = state.get(name, {})
        plan, tr = _normalize(pair.get("plan", []), max_steps, ignore, match_mode)
        truncated = truncated or tr

    if actual_json not in (None, "", [], {}):
        decoded_actual = _decode_side(actual_json)
        if decoded_actual is None:
            return done(False, "actual_json must be a list of steps or a JSON string of a list.")
        actual, tr = _normalize(decoded_actual, max_steps, ignore, match_mode)
        truncated = truncated or tr
    else:
        pair = state.get(name, {})
        actual, tr = _normalize(pair.get("actual", []), max_steps, ignore, match_mode)
        truncated = truncated or tr

    # Never fabricate a missing plan: an empty plan is a clean, no-drift result
    # with a set_plan hint rather than a pile of "added" steps.
    if not plan:
        analysis = {
            "rows": [], "counts": {"matched": 0, "out_of_order": 0, "skipped": 0,
                                   "added": 0, "planned": 0, "actual": len(actual)},
            "adherence": 0.0, "drifted": False, "first_divergence": None,
            "skipped": [], "added": [], "truncated": truncated,
            "next_action": _clean_str(
                'No planned steps to compare. execute with {"op":"set_plan","plan_json":"[{\\"label\\":\\"search\\"},{\\"label\\":\\"draft\\"}]"} or pass plan_json.',
                2000,
            ),
        }
        return done(True, analysis=analysis)

    analysis = _align(plan, actual, match_mode, count_reorder, max_rows, max_chars, deadline)
    analysis["next_action"] = _handoff(analysis["drifted"], name, analysis, plan, actual, max_chars)
    return done(True, analysis=analysis)


def generate_plan_drift_interface(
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
    if params.get("name") or res.get("name"):
        request_lines.append(f"  Pair: {_clean_str(params.get('name') or res.get('name'), 64)}")

    def success_lines(r: dict):
        counts = r.get("counts", {}) or {}
        lines = [
            f"  Plan: {counts.get('planned', 0)}  Actual: {counts.get('actual', 0)}  "
            f"Matched: {counts.get('matched', 0)}  Skipped: {counts.get('skipped', 0)}  "
            f"Added: {counts.get('added', 0)}  Reordered: {counts.get('out_of_order', 0)}  "
            f"Adherence: {r.get('adherence', 0.0)}  Drifted: {'yes' if r.get('drifted') else 'no'}",
        ]
        for row in r.get("rows", [])[:30]:
            if not isinstance(row, dict):
                continue
            pidx = row.get("planned_index")
            aidx = row.get("actual_index")
            lines.append(
                f"  {row.get('verdict', '?'):<12} {row.get('label', '?')} "
                f"({pidx if pidx is not None else '-'}/{aidx if aidx is not None else '-'}) "
                f"[{row.get('app') or '-'}] - {row.get('reason', '')}"
            )
        if r.get("skipped"):
            lines.append(f"  Skipped: {', '.join(str(x) for x in r['skipped'])}")
        if r.get("added"):
            lines.append(f"  Added: {', '.join(str(x) for x in r['added'])}")
        if r.get("pairs"):
            lines.append(f"  Pairs: {', '.join(str(p.get('name')) for p in r['pairs'] if isinstance(p, dict))}")
        if r.get("pair"):
            lines.append(f"  Pair: {_json_line(r['pair'], 300)}")
        div = r.get("first_divergence")
        if div:
            lines.append(f"  First divergence: {div.get('label')} [{div.get('verdict')}] - {div.get('reason', '')}")
        if r.get("next_action"):
            lines.append(f"  Next: {_clean_str(r['next_action'], 600)}")
        if r.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "plan_drift",
        tab_label,
        request_lines,
        res if res else None,
        success_lines,
        'Not executed yet. Run execute with {"plan_json":"[{\\"label\\":\\"search\\"},{\\"label\\":\\"draft\\"}]","actual_json":"[{\\"label\\":\\"search\\"},{\\"label\\":\\"draft\\"}]"}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class PlanDriftHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_plan_drift_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        if not config and agent_id and ctx is not None:
            try:
                config = ctx.get_app_config(agent_id, "plan_drift") or {}
            except Exception:
                config = {}

        state = params.get("state_json")
        if not isinstance(state, (dict, str)):
            state = None
            for tab in _live_tabs(ctx, agent_id):
                if tab.get("app_id") == "plan_drift" and (
                    not tab_label or tab.get("tab_label") == tab_label
                ):
                    candidate = tab["params"].get("state_json")
                    if isinstance(candidate, (dict, str)):
                        state = candidate
                        break

        result = execute_plan_drift(
            state_json=state,
            op=params.get("op", "analyze") or "analyze",
            name=params.get("name", "default") or "default",
            plan_json=params.get("plan_json"),
            actual_json=params.get("actual_json"),
            match_mode=params.get("match_mode", config.get("match_mode", "label")) or "label",
            count_reorder=params.get("count_reorder", config.get("count_reorder", True)),
            ignore_labels=params.get("ignore_labels", "[]"),
            max_steps=params.get("max_steps", config.get("max_steps", _DEFAULT_MAX_STEPS)),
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
                "app_id": "plan_drift",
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
            return result.get("past_action_summary") or "plan_drift ran"
        return f"plan_drift failed: {result.get('error', 'unknown error')}"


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
