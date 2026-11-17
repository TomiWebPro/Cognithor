"""Per-agent tab-state for/while primitive for composing apps.

Extension-only: imports are limited to AppHandler + apps._lib.*. Named loops
live in an explicit `loops_state` param echoed to this tab via _update_tabs
after every op — the tab is the single source of truth (issue #115), so no
process-global dict is used. `step` builds its context from an explicit dict,
optionally merged from a handoff_card card or allowlisted live-tab fields read
through the injected context (preferring the accepted _lib/tabs.py helper).
No filesystem/network I/O and no code execution.
"""
from __future__ import annotations

import json
import re
import time
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_text, truncate_lines
from core.app.app_manager import AppHandler

_DEFAULT_MAX_ITERATIONS = 3
_HARD_MAX_ITERATIONS = 20
_DEFAULT_MAX_LOOPS = 6
_HARD_MAX_LOOPS = 12
_DEFAULT_MAX_CHARS = 300
_HARD_MAX_CHARS = 1000
_INTERFACE_LINES = 50
_VALID_OPS = ("start", "step", "list", "get", "clear")
_COND_OPS = ("eq", "ne", "contains", "gt", "lt", "exists")
_LIVE_KEYS = ("success", "ok", "status", "error", "value", "count", "match_count",
              "returned_count", "path", "url", "exit_code", "step_count",
              "iteration", "past_action_summary")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_MISSING = object()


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


def _capped_value(value, max_chars: int):
    """Return (JSON-safe capped scalar, was_truncated)."""
    if value is None or isinstance(value, bool) or isinstance(value, (int, float)):
        return value, False
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = _CONTROL_RE.sub(" ", text).strip()
    out, was, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return out, was or out.strip() != text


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


def _parse_list(raw):
    if isinstance(raw, list):
        return list(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return list(parsed) if isinstance(parsed, list) else None
    return []


def _state_from(raw) -> dict:
    parsed = _parse_obj(raw)
    return parsed if isinstance(parsed, dict) else {}


def _field(rec, name: str, default=None):
    if isinstance(rec, dict):
        return rec.get(name, default)
    try:
        if name in rec.keys():
            return rec[name]
    except Exception:
        pass
    return getattr(rec, name, default)


def _live_tabs(ctx, agent_id: str, max_tabs: int = 40) -> list[dict]:
    """Read open tabs through the injected context (read-only)."""
    if not agent_id:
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


def _normalise_tab(rec) -> dict:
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


def _normalise_conditions(raw, max_conditions: int = 12):
    """Validate a stop-condition list, returning (conditions, error)."""
    conditions = _parse_list(raw)
    if conditions is None:
        return None, "stop_conditions must be a list of {field, op, value}."
    if len(conditions) > max_conditions:
        conditions = conditions[:max_conditions]
    out = []
    for cond in conditions:
        if not isinstance(cond, dict):
            return None, "each condition must be a {field, op, value} object."
        op = _clean_str(cond.get("op"), 16)
        field = _clean_str(cond.get("field"), 64)
        if op not in _COND_OPS:
            return None, f"unknown condition op {op!r} (want one of {_COND_OPS})."
        if not field:
            return None, "each condition requires a non-empty 'field'."
        out.append({"field": field, "op": op, "value": cond.get("value")})
    return out, ""


def _norm_actual(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    return str(value)


def _eval_condition(cond: dict, context: dict):
    """Return (passed, actual_repr) for one condition against a context."""
    op, field, expected = cond["op"], cond["field"], cond.get("value")
    actual = context.get(field, _MISSING)
    if op == "exists":
        present = actual is not _MISSING and actual not in (None, "", [], {})
        return present, _norm_actual(actual) if actual is not _MISSING else "(missing)"
    if actual is _MISSING:
        return False, "(missing)"
    if op in ("eq", "ne"):
        equal = _norm_actual(actual) == _norm_actual(expected)
        return (equal if op == "eq" else not equal), _norm_actual(actual)
    if op == "contains":
        if isinstance(actual, (list, tuple, set)):
            found = expected in actual
        else:
            found = _norm_actual(expected) in _norm_actual(actual)
        return found, _norm_actual(actual)
    if op in ("gt", "lt"):
        try:
            a, e = float(actual), float(expected)
            passed = a > e if op == "gt" else a < e
        except (TypeError, ValueError):
            a, e = _norm_actual(actual), _norm_actual(expected)
            passed = a > e if op == "gt" else a < e
        return passed, _norm_actual(actual)
    return False, _norm_actual(actual)


def _summarise_loops(state: dict) -> list[dict]:
    return [
        {
            "name": name,
            "app_id": loop.get("app_id", ""),
            "iteration": loop.get("iteration", 0),
            "max_iterations": loop.get("max_iterations", _DEFAULT_MAX_ITERATIONS),
            "done": bool(loop.get("done", False)),
        }
        for name, loop in state.items()
    ]


def execute_loop_control(
    *,
    loops=None,
    seed_loops=None,
    op="step",
    name="",
    app_id="",
    params=None,
    iteration_field="iteration",
    max_iterations=_DEFAULT_MAX_ITERATIONS,
    stop_conditions=None,
    context=None,
    card_fields=None,
    live_fields=None,
    max_loops=_DEFAULT_MAX_LOOPS,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=5,
    agent_id="",
) -> dict:
    max_loops = _clamp_int(max_loops, _DEFAULT_MAX_LOOPS, 1, _HARD_MAX_LOOPS)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, 5, 1, 30)
    op = op if op in _VALID_OPS else "step"
    name = _clean_str(name, 64)
    deadline = time.monotonic() + timeout_seconds
    truncated = False

    state = _state_from(loops)
    if not state and seed_loops:
        state = _state_from(seed_loops)
    out_loop: Optional[dict] = None
    iteration = 0
    loop_max = 0
    done = False
    reason = ""
    next_params = ""

    def done_result(ok, err=""):
        return {
            "success": ok,
            "op": op,
            "name": name,
            "loops": _summarise_loops(state),
            "loop": out_loop,
            "iteration": iteration,
            "max_iterations": loop_max or max_iterations,
            "done": done,
            "reason": reason,
            "next_params": next_params,
            "error": err,
            "truncated": truncated,
            "agent_id": agent_id,
            "loops_state": state,
            "past_action_summary": (
                f"loop_control: {op} -> {name} {iteration}/{loop_max or max_iterations} done={done}"
                + (" (truncated)" if truncated else "")
            ) if ok else f"loop_control failed: {err}",
        }

    if op == "start":
        if not name:
            return done_result(False, "op=start requires a non-empty 'name'.")
        target = _clean_str(app_id, 64)
        if not target:
            return done_result(False, "op=start requires a non-empty 'app_id'.")
        base = _parse_obj(params)
        if base is None:
            return done_result(False, "op=start requires 'params' to be an object.")
        loop_max = _clamp_int(max_iterations, _DEFAULT_MAX_ITERATIONS, 1, _HARD_MAX_ITERATIONS)
        field = _clean_str(iteration_field, 64) or "iteration"
        conds, cerr = _normalise_conditions(stop_conditions or [])
        if cerr:
            return done_result(False, cerr)
        if name not in state and len(state) >= max_loops:
            for oldest in list(state)[: max(1, max_loops // 4)]:
                state.pop(oldest, None)
            truncated = True
        state[name] = {
            "app_id": target,
            "params": base,
            "iteration_field": field,
            "max_iterations": loop_max,
            "stop_conditions": conds or [],
            "iteration": 0,
            "done": False,
            "done_reason": "",
        }
        out_loop = state[name]
        reason = "continue"

    elif op == "step":
        loop = state.get(name)
        if loop is None:
            return done_result(False, f"Unknown loop: {name or '(none)'}. Run op=start first.")
        loop_max = _clamp_int(loop.get("max_iterations"), _DEFAULT_MAX_ITERATIONS, 1, _HARD_MAX_ITERATIONS)
        iteration = int(loop.get("iteration", 0) or 0)

        # Re-stepping an already-finished loop reports exhaustion cleanly.
        if loop.get("done"):
            done = True
            reason = loop.get("done_reason") or "max_iterations"
            out_loop = loop
            return done_result(True)

        ctx = _parse_obj(context) or {}
        if isinstance(card_fields, dict):
            ctx = {**card_fields, **ctx}  # explicit context wins over card fields
        if isinstance(live_fields, dict):
            for key in _LIVE_KEYS:
                if key in live_fields and key not in ctx:
                    ctx[key] = live_fields[key]
        clean_ctx = {}
        for key, value in ctx.items():
            if time.monotonic() > deadline:
                truncated = True
                break
            capped, was_trunc = _capped_value(value, max_chars)
            clean_ctx[_clean_str(key, 64)] = capped
            truncated = truncated or was_trunc
        if not clean_ctx:
            return done_result(False, "op=step requires a non-empty 'context' (or a card / live-tab fields).")

        conds = loop.get("stop_conditions", [])
        stop_hit = bool(conds)
        matched = []
        for cond in conds:
            if time.monotonic() > deadline:
                truncated = True
                stop_hit = False
                break
            passed, actual = _eval_condition(cond, clean_ctx)
            matched.append({"field": cond.get("field", ""), "op": cond.get("op", ""),
                            "value": cond.get("value"), "actual": actual})
            if not passed:  # all conditions must hold to stop
                stop_hit = False
                break
        out_loop = loop

        if stop_hit:
            done = True
            reason = "stop_condition"
            loop["done"] = True
            loop["done_reason"] = "stop_condition"
            loop["matched_conditions"] = matched[:12]
        elif iteration >= loop_max:
            done = True
            reason = "max_iterations"
            loop["done"] = True
            loop["done_reason"] = "max_iterations"
        else:
            iteration += 1
            params_out = dict(loop.get("params") or {})
            params_out[loop.get("iteration_field", "iteration")] = iteration
            next_params, was_trunc, _ = truncate_text(
                json.dumps({"app_id": loop.get("app_id", ""), "params": params_out},
                           ensure_ascii=False, separators=(",", ":")),
                max_chars=max_chars, marker="...",
            )
            truncated = truncated or was_trunc
            loop["iteration"] = iteration
            reason = "continue"
            if iteration >= loop_max:
                # This pass still emits its params; the *next* step reports exhausted.
                loop["done"] = True
                loop["done_reason"] = "max_iterations"

    elif op == "get":
        loop = state.get(name)
        if loop is None:
            return done_result(False, f"Unknown loop: {name or '(none)'}.")
        out_loop = loop
        loop_max = _clamp_int(loop.get("max_iterations"), _DEFAULT_MAX_ITERATIONS, 1, _HARD_MAX_ITERATIONS)
        iteration = int(loop.get("iteration", 0) or 0)
        done = bool(loop.get("done", False))
        reason = loop.get("done_reason") or ("continue" if not done else "max_iterations")

    elif op == "clear":
        state = {}

    # op == "list" — no mutation
    return done_result(True)


def generate_loop_control_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")
    agent = _clean_str(params.get("agent_id") or (result or {}).get("agent_id"), 64)
    request_lines = []
    if agent:
        request_lines.append(f"  Agent: {agent}")
    if params.get("op"):
        request_lines.append(f"  Op: {params.get('op')}")
    if params.get("name"):
        request_lines.append(f"  Name: {_clean_str(params.get('name'), 64)}")

    def success_lines(res: dict):
        loop = res.get("loop") or {}
        imax = res.get("max_iterations", loop.get("max_iterations", _DEFAULT_MAX_ITERATIONS))
        lines = [
            f"  Loop: {res.get('name') or '(none)'}  {res.get('iteration', 0)}/{imax}",
            f"  Last: done={res.get('done')} reason={res.get('reason') or '-'}",
        ]
        if res.get("next_params"):
            lines.append(f"  Next: {loop.get('app_id', '')}")
            lines.append(f"  Next params: {res['next_params']}")
        for row in res.get("loops", [])[:12]:
            lines.append(
                f"  - {row.get('name')}: {row.get('app_id', '')} "
                f"{row.get('iteration', 0)}/{row.get('max_iterations', _DEFAULT_MAX_ITERATIONS)} "
                f"done={row.get('done')}"
            )
        if res.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "loop_control",
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Run execute with {"op": "start", "name": "retry", "app_id": "fetch_url", "max_iterations": 3}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=12000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class LoopControlHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_loop_control_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        op = params.get("op", "step") or "step"

        # Canonical state: explicit param first, else read it back from this
        # app's own open tab (tabs are the source of truth — no module global).
        state = params.get("loops_state")
        if not isinstance(state, dict):
            state = {}
            for tab in _live_tabs(ctx, agent_id):
                if tab.get("app_id") == "loop_control" and (
                    not tab_label or tab.get("tab_label") == tab_label
                ):
                    candidate = tab["params"].get("loops_state")
                    if isinstance(candidate, dict):
                        state = candidate
                        break

        # Optional card/live-tab context sources (read-only on other tabs).
        card_fields = _parse_obj(params.get("card_data")) or None
        live_fields = None
        tabs = None
        if op == "step" and agent_id:
            tabs = _live_tabs(ctx, agent_id)
            card_name = _clean_str(params.get("card"), 64)
            if card_name and card_fields is None:
                cards_state = params.get("cards_state")
                if not isinstance(cards_state, dict):
                    for tab in tabs:
                        candidate = tab["params"].get("cards_state")
                        if isinstance(candidate, dict):
                            cards_state = candidate
                            break
                if isinstance(cards_state, dict) and card_name in cards_state:
                    card_fields = cards_state[card_name]
            tab_sel = _clean_str(params.get("tab_label"), 80)
            if tab_sel:
                for tab in tabs:
                    if tab.get("tab_label") == tab_sel or tab.get("app_id") == tab_sel:
                        res = tab["params"].get("result") or tab["params"].get("last_result")
                        if isinstance(res, dict):
                            live_fields = res
                        break

        result = execute_loop_control(
            loops=state,
            seed_loops=params.get("seedLoops", params.get("seed_loops")),
            op=op,
            name=params.get("name", "") or "",
            app_id=params.get("app_id", "") or "",
            params=params.get("params"),
            iteration_field=params.get("iteration_field", "iteration") or "iteration",
            max_iterations=params.get("max_iterations", config.get("max_iterations", _DEFAULT_MAX_ITERATIONS)),
            stop_conditions=params.get("stop_conditions"),
            context=params.get("context"),
            card_fields=card_fields,
            live_fields=live_fields,
            max_loops=params.get("max_loops", config.get("max_loops", _DEFAULT_MAX_LOOPS)),
            max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
            timeout_seconds=params.get("timeout_seconds", 5),
            agent_id=agent_id,
        )
        if tab_label and result.get("success"):
            stored = {
                k: v for k, v in result.items()
                if not k.startswith("_") and k != "loops_state"
            }
            result["_update_tabs"] = [{
                "app_id": "loop_control",
                "tab_label": tab_label,
                "params": {
                    "result": stored,
                    "loops_state": result["loops_state"],
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "loop_control ran"
        return f"loop_control failed: {result.get('error', 'unknown error')}"
