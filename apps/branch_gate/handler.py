"""Per-agent tab-state conditional router for composing apps.

Extension-only: imports are limited to AppHandler + apps._lib.*. Named branch
sets live in an explicit `branch_sets_state` param echoed to this tab via
_update_tabs after every op — the tab is the single source of truth (issue #115),
so no process-global dict is used. `eval` builds its context from an explicit
dict, optionally merged from a handoff_card card or allowlisted live-tab fields
read through the injected context (preferring the accepted _lib/tabs.py helper).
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

_DEFAULT_MAX_BRANCHES = 6
_HARD_MAX_BRANCHES = 12
_DEFAULT_MAX_CONDITIONS = 4
_HARD_MAX_CONDITIONS = 12
_DEFAULT_MAX_CHARS = 300
_HARD_MAX_CHARS = 1000
_INTERFACE_LINES = 25
_VALID_OPS = ("set", "eval", "list", "get", "clear")
_COND_OPS = ("eq", "ne", "contains", "gt", "lt", "exists")
_LIVE_KEYS = ("success", "status", "error", "match_count", "returned_count", "path",
              "url", "tab_id", "exit_code", "step_count", "past_action_summary")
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


def _normalise_conditions(raw, max_conditions: int):
    """Validate a condition list, returning (conditions, error)."""
    conditions = _parse_list(raw)
    if conditions is None:
        return None, "conditions must be a list of {field, op, value}."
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


def execute_branch_gate(
    *,
    branch_sets=None,
    seed_gate_sets=None,
    op="eval",
    name="",
    conditions=None,
    branches=None,
    default_branch="",
    context=None,
    card_fields=None,
    live_fields=None,
    max_branches=_DEFAULT_MAX_BRANCHES,
    max_conditions=_DEFAULT_MAX_CONDITIONS,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=5,
    agent_id="",
) -> dict:
    max_branches = _clamp_int(max_branches, _DEFAULT_MAX_BRANCHES, 1, _HARD_MAX_BRANCHES)
    max_conditions = _clamp_int(max_conditions, _DEFAULT_MAX_CONDITIONS, 1, _HARD_MAX_CONDITIONS)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, 5, 1, 30)
    op = op if op in _VALID_OPS else "eval"
    name = _clean_str(name, 64)
    deadline = time.monotonic() + timeout_seconds
    truncated = False

    state = _state_from(branch_sets)
    if not state and seed_gate_sets:
        state = _state_from(seed_gate_sets)
    out_gate: Optional[dict] = None
    branch_name = ""
    chosen: Optional[dict] = None
    matched: list[dict] = []
    next_params = ""
    used_default = False
    error = ""

    def done(ok, err=""):
        gate_list = [
            {"name": gname, "branches": list(gate.get("branches", {})),
             "default_branch": gate.get("default_branch", "")}
            for gname, gate in state.items()
        ]
        return {
            "success": ok,
            "op": op,
            "name": name,
            "branch_sets": gate_list,
            "gate": out_gate,
            "branch_name": branch_name,
            "chosen": chosen,
            "matched_conditions": matched,
            "next_params": next_params,
            "used_default": used_default,
            "error": err,
            "truncated": truncated,
            "agent_id": agent_id,
            "branch_sets_state": state,
            "past_action_summary": (
                f"branch_gate: {op} -> branch={branch_name} default={used_default}"
                + (" (truncated)" if truncated else "")
            ) if ok else f"branch_gate failed: {err}",
        }

    if op == "set":
        if not name:
            return done(False, "op=set requires a non-empty 'name'.")
        raw_branches = _parse_obj(branches)
        if not raw_branches:
            return done(False, "op=set requires a non-empty 'branches' map.")
        shared, cerr = _normalise_conditions(conditions, max_conditions)
        if cerr:
            return done(False, cerr)
        norm_branches = {}
        for bname, spec in list(raw_branches.items())[:max_branches]:
            bname = _clean_str(bname, 64)
            if not bname or not isinstance(spec, dict):
                return done(False, f"Invalid branch {bname!r}.")
            target = _clean_str(spec.get("app_id"), 64)
            if not target:
                return done(False, f"Branch '{bname}' requires an 'app_id'.")
            bparams = _parse_obj(spec.get("params")) or {}
            bconds, berr = _normalise_conditions(
                spec.get("conditions") if spec.get("conditions") is not None else (shared or []),
                max_conditions,
            )
            if berr:
                return done(False, berr)
            norm_branches[bname] = {"app_id": target, "params": bparams, "conditions": bconds or []}
        if len(raw_branches) > max_branches:
            truncated = True
        default_branch = _clean_str(default_branch, 64)
        if not default_branch or default_branch not in norm_branches:
            return done(False, f"default_branch {default_branch!r} must name one of the branches.")
        state[name] = {
            "conditions": shared or [],
            "branches": norm_branches,
            "default_branch": default_branch,
        }
        out_gate = state[name]
        branch_name = default_branch
        chosen = {"app_id": norm_branches[default_branch]["app_id"],
                  "params": norm_branches[default_branch]["params"]}

    elif op == "eval":
        gate = state.get(name)
        if gate is None:
            return done(False, f"Unknown branch set: {name or '(none)'}. Run op=set first.")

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
            return done(False, "op=eval requires a non-empty 'context' (or a card / live-tab fields).")

        winner = None
        for bname, spec in gate.get("branches", {}).items():
            conds = spec.get("conditions", [])
            branch_matched = []
            ok = True
            for cond in conds:
                if time.monotonic() > deadline:
                    truncated = True
                    ok = False
                    break
                passed, actual = _eval_condition(cond, clean_ctx)
                branch_matched.append({
                    "field": cond.get("field", ""), "op": cond.get("op", ""),
                    "value": cond.get("value"), "actual": actual,
                })
                if not passed:
                    ok = False
                    break
            if ok:
                winner = (bname, spec, branch_matched)
                break
        if winner is None:
            default = gate.get("default_branch", "")
            spec = gate.get("branches", {}).get(default)
            if spec is None:
                return done(False, f"Default branch {default!r} is missing from the gate.")
            winner = (default, spec, [])
            used_default = True
        branch_name, spec, matched = winner
        chosen = {"app_id": spec.get("app_id", ""), "params": spec.get("params", {})}
        next_params, was_trunc, _ = truncate_text(
            json.dumps({"app_id": chosen["app_id"], "params": chosen["params"]},
                       ensure_ascii=False, separators=(",", ":")),
            max_chars=max_chars, marker="...",
        )
        truncated = truncated or was_trunc
        out_gate = gate

    elif op == "get":
        gate = state.get(name)
        if gate is None:
            return done(False, f"Unknown branch set: {name or '(none)'}.")
        out_gate = gate

    elif op == "clear":
        state = {}

    # op == "list" — no mutation
    return done(True, error)


def generate_branch_gate_interface(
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
        gate = res.get("gate") or {}
        lines = [
            f"  Gate: {res.get('name') or '(none)'}  Branches: {len(gate.get('branches', {}))}",
        ]
        if res.get("branch_name"):
            lines.append(f"  Branch: {res.get('branch_name')} (used_default={res.get('used_default')})")
        if res.get("chosen"):
            lines.append(f"  Next: {res.get('chosen', {}).get('app_id', '')}")
        if res.get("next_params"):
            lines.append(f"  Next params: {res.get('next_params')}")
        for bname, spec in list(gate.get("branches", {}).items())[:8]:
            conds = ", ".join(
                f"{c.get('field')}{c.get('op')}{_norm_actual(c.get('value'))}"
                for c in spec.get("conditions", [])
            )
            lines.append(f"  - {bname}: {spec.get('app_id', '')} [{conds}]")
        branch_sets = res.get("branch_sets", [])
        if branch_sets and not gate:
            lines.append("  Sets: " + ", ".join(g["name"] for g in branch_sets[:8]))
        if res.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "branch_gate",
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Run execute with {"op": "eval", "context": {...}}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class BranchGateHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_branch_gate_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        op = params.get("op", "eval") or "eval"

        # Canonical state: explicit param first, else read it back from this
        # app's own open tab (tabs are the source of truth — no module global).
        state = params.get("branch_sets_state")
        if not isinstance(state, dict):
            state = {}
            for tab in _live_tabs(ctx, agent_id):
                if tab.get("app_id") == "branch_gate" and (
                    not tab_label or tab.get("tab_label") == tab_label
                ):
                    candidate = tab["params"].get("branch_sets_state")
                    if isinstance(candidate, dict):
                        state = candidate
                        break

        # Optional card/live-tab context sources (read-only on other tabs).
        card_fields = _parse_obj(params.get("card_data")) or None
        live_fields = None
        tabs = None
        if op == "eval" and agent_id:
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

        result = execute_branch_gate(
            branch_sets=state,
            seed_gate_sets=params.get("seedGateSets", params.get("seed_gate_sets")),
            op=op,
            name=params.get("name", "") or "",
            conditions=params.get("conditions"),
            branches=params.get("branches"),
            default_branch=params.get("default_branch", "") or "",
            context=params.get("context"),
            card_fields=card_fields,
            live_fields=live_fields,
            max_branches=params.get("max_branches", config.get("max_branches", _DEFAULT_MAX_BRANCHES)),
            max_conditions=params.get("max_conditions", config.get("max_conditions", _DEFAULT_MAX_CONDITIONS)),
            max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
            timeout_seconds=params.get("timeout_seconds", 5),
            agent_id=agent_id,
        )
        if tab_label and result.get("success"):
            stored = {
                k: v for k, v in result.items()
                if not k.startswith("_") and k != "branch_sets_state"
            }
            result["_update_tabs"] = [{
                "app_id": "branch_gate",
                "tab_label": tab_label,
                "params": {
                    "result": stored,
                    "branch_sets_state": result["branch_sets_state"],
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "branch_gate ran"
        return f"branch_gate failed: {result.get('error', 'unknown error')}"
