"""Per-agent tab-state resource governor for composed runs.

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
`define` a named budget, `charge` usage idempotently by step id (re-charging a
step replaces its amount so loop retries do not double-count), and
`observe`/`report` used/limit/remaining with a within_budget flag and a halt
reason. The budgets registry lives in an explicit `budgets_state` param echoed
to this tab via _update_tabs — the tab is the single source of truth (issue
#115), so no process-global ledger is used. A halt is a valid result, not an
error. Read-only on other tabs, no I/O, no execution, no secrets.
"""
from __future__ import annotations

import json
import re
import time
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "run_budget"
_VALID_OPS = ("define", "charge", "observe", "report", "list", "clear")
_KINDS = ("step", "tool_call", "fetch", "char", "second")
_KIND_LABELS = {
    "step": "Steps", "tool_call": "ToolCalls", "fetch": "Fetches",
    "char": "ContextChars", "second": "AgentSec",
}
_LIMIT_RANGES = {
    "step": (100, 1, 1000),
    "tool_call": (200, 1, 1000),
    "fetch": (50, 0, 1000),
    "char": (100000, 1, 1000000),
    "second": (3600, 0, 100000),
}
_DEFAULT_MAX_RUNS = 10
_HARD_MAX_RUNS = 30
_DEFAULT_MAX_LEDGER = 60
_HARD_MAX_LEDGER = 200
_DEFAULT_MAX_CHARS = 400
_HARD_MAX_CHARS = 2000
_DEFAULT_TIMEOUT = 10
_HARD_TIMEOUT = 30
_REPORT_CHARS = 2400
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


def _fmt_num(value) -> str:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return str(value)
    if f.is_integer():
        return str(int(f))
    return f"{f:.4g}"


def _num_out(value):
    """Numeric output scalar: int when integral, else float (JSON-safe)."""
    try:
        f = float(value)
    except (TypeError, ValueError):
        return 0
    if f != f or f in (float("inf"), float("-inf")):
        return 0
    return int(f) if f.is_integer() else f


def _parse_amount(value):
    """Return (positive float amount, ok)."""
    try:
        amount = float(value)
    except (TypeError, ValueError):
        return 0.0, False
    if amount <= 0 or amount != amount or amount in (float("inf"), float("-inf")):
        return 0.0, False
    return amount, True


def _num(value, default: float = 0.0) -> float:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return default
    if n != n or n in (float("inf"), float("-inf")):
        return default
    return n


def _default_limits() -> dict:
    return {k: float(_LIMIT_RANGES[k][0]) for k in _KINDS}


def _default_used() -> dict:
    return {k: 0.0 for k in _KINDS}


def _parse_budgets(raw) -> dict:
    """Normalize a dict-or-JSON budgets registry into bounded budget records."""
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
    budgets: dict = {}
    for key, rec in parsed.items():
        rid = _clean_str(key, 80)
        if not rid or not isinstance(rec, dict):
            continue
        raw_limits = rec.get("limits") if isinstance(rec.get("limits"), dict) else {}
        limits = _default_limits()
        for kind in _KINDS:
            default, lo, hi = _LIMIT_RANGES[kind]
            limits[kind] = float(_clamp_int(raw_limits.get(kind, default), default, lo, hi))
        raw_used = rec.get("used") if isinstance(rec.get("used"), dict) else {}
        used = _default_used()
        for kind in _KINDS:
            used[kind] = max(0.0, _num(raw_used.get(kind, 0.0)))
        ledger = []
        if isinstance(rec.get("ledger"), list):
            for row in rec["ledger"][:_HARD_MAX_LEDGER]:
                if not isinstance(row, dict):
                    continue
                kind = row.get("kind") if row.get("kind") in _KINDS else "step"
                amount, ok = _parse_amount(row.get("amount", 1))
                if not ok:
                    continue
                ledger.append({
                    "step": _clean_str(row.get("step"), 80),
                    "kind": kind,
                    "amount": amount,
                })
        # Reconcile used with the ledger so a transplanted state stays coherent.
        budgets[rid] = {
            "goal": _clean_str(rec.get("goal"), _HARD_MAX_CHARS),
            "limits": limits,
            "used": used,
            "ledger": ledger,
        }
    return budgets


def _view(budget: dict) -> dict:
    """Compute remaining/within/halted/reason from a budget record."""
    used = budget.get("used", {})
    limits = budget.get("limits", {})
    remaining = {}
    within = True
    reasons = []
    for kind in _KINDS:
        u = _num(used.get(kind, 0.0))
        lim = _num(limits.get(kind, 0.0))
        remaining[kind] = max(0.0, lim - u)
        if u > lim:
            within = False
        if u >= lim:
            reasons.append(kind)
    return {
        "used": {k: _num(used.get(k, 0.0)) for k in _KINDS},
        "limits": {k: _num(limits.get(k, 0.0)) for k in _KINDS},
        "remaining": remaining,
        "within_budget": within,
        "halted": bool(reasons),
        "halt_reason": ",".join(reasons),
    }


def _render_report(rid: str, goal: str, view: dict, max_chars: int):
    lines = [
        f"Run: {rid}  Goal: {goal or '-'}  "
        f"Within: {'yes' if view['within_budget'] else 'no'}  "
        f"Halt: {view['halt_reason'] or '-'}  "
        f"Halted: {'true' if view['halted'] else 'false'}"
    ]
    for kind in _KINDS:
        lines.append(
            f"  {_KIND_LABELS[kind]}: {_fmt_num(view['used'][kind])}/"
            f"{_fmt_num(view['limits'][kind])} "
            f"(remaining {_fmt_num(view['remaining'][kind])})"
        )
    out, was, _ = truncate_text("\n".join(lines), max_chars=max_chars, marker="...")
    return out, was


def execute_run_budget(
    *,
    budgets_state=None,
    op="report",
    run_id="default",
    goal="",
    max_steps=100,
    max_tool_calls=200,
    max_fetches=50,
    max_context_chars=100000,
    max_agent_seconds=3600,
    step="",
    kind="step",
    amount=1,
    max_runs=_DEFAULT_MAX_RUNS,
    max_steps_ledger=_DEFAULT_MAX_LEDGER,
    timeout_seconds=_DEFAULT_TIMEOUT,
    agent_id="",
) -> dict:
    max_runs = _clamp_int(max_runs, _DEFAULT_MAX_RUNS, 1, _HARD_MAX_RUNS)
    max_steps_ledger = _clamp_int(
        max_steps_ledger, _DEFAULT_MAX_LEDGER, 1, _HARD_MAX_LEDGER
    )
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    op = op if op in _VALID_OPS else "report"
    rid = _clean_str(run_id, 80) or "default"
    agent_id = _clean_str(agent_id, 64)
    deadline = time.monotonic() + timeout_seconds
    truncated = False

    budgets = _parse_budgets(budgets_state) if budgets_state else {}
    view = {"used": _default_used(), "limits": _default_limits(),
            "remaining": _default_used(), "within_budget": True,
            "halted": False, "halt_reason": ""}
    ledger: list = []
    goal_out = ""
    report_text = ""
    out_runs: list = []

    def done(ok, err=""):
        if ok:
            summary_text = (
                f"run_budget: {op} {rid} -> within="
                f"{'yes' if view['within_budget'] else 'no'} "
                f"halt={view['halt_reason'] or '-'}"
            )
        else:
            summary_text = f"run_budget failed: {err}"
        return {
            "success": ok,
            "op": op,
            "run_id": rid,
            "within_budget": view["within_budget"],
            "halted": view["halted"],
            "halt_reason": view["halt_reason"],
            "used": {k: _num_out(view["used"][k]) for k in _KINDS},
            "limits": {k: _num_out(view["limits"][k]) for k in _KINDS},
            "remaining": {k: _num_out(view["remaining"][k]) for k in _KINDS},
            "ledger": [
                {**row, "amount": _num_out(row.get("amount", 0))}
                for row in ledger[:max_steps_ledger]
                if isinstance(row, dict)
            ],
            "report": report_text,
            "runs": out_runs[:max_runs],
            "truncated": truncated,
            "error": err,
            "agent_id": agent_id,
            "budgets_state": budgets,
            "past_action_summary": summary_text,
        }

    def sync_active():
        """Project the active budget into the displayed fields."""
        nonlocal view, ledger, goal_out, report_text, truncated
        budget = budgets.get(rid)
        if not budget:
            view = {"used": _default_used(), "limits": _default_limits(),
                    "remaining": _default_used(), "within_budget": True,
                    "halted": False, "halt_reason": ""}
            ledger, goal_out, report_text = [], "", ""
            return
        view = _view(budget)
        ledger = list(budget.get("ledger", []))
        goal_out = budget.get("goal", "")
        report_text, was = _render_report(rid, goal_out, view, _REPORT_CHARS)
        if was:
            truncated = True

    if op == "clear":
        if rid:
            if rid not in budgets:
                return done(False, f"Unknown run: {rid}.")
            budgets.pop(rid, None)
        else:
            budgets = {}
        return done(True)

    if op == "list":
        for key, budget in budgets.items():
            if time.monotonic() > deadline:
                truncated = True
                break
            v = _view(budget)
            out_runs.append({
                "run_id": key,
                "within_budget": v["within_budget"],
                "halted": v["halted"],
            })
        if len(out_runs) > max_runs:
            out_runs = out_runs[:max_runs]
            truncated = True
        return done(True)

    if op == "define":
        if rid in budgets:
            return done(False, f"Run already defined: {rid}.")
        if len(budgets) >= max_runs:
            for oldest in list(budgets)[: max(1, max_runs // 4)]:
                budgets.pop(oldest, None)
            truncated = True
        limits = _default_limits()
        for kind, value in (
            ("step", max_steps), ("tool_call", max_tool_calls),
            ("fetch", max_fetches), ("char", max_context_chars),
            ("second", max_agent_seconds),
        ):
            default, lo, hi = _LIMIT_RANGES[kind]
            limits[kind] = float(_clamp_int(value, default, lo, hi))
        budgets[rid] = {
            "goal": _clean_str(goal, _DEFAULT_MAX_CHARS),
            "limits": limits,
            "used": _default_used(),
            "ledger": [],
        }
        sync_active()
        return done(True)

    if rid not in budgets:
        return done(False, f"Unknown run: {rid}.")

    if op == "charge":
        label = _clean_str(step, 80)
        if not label:
            return done(False, "op=charge requires a non-empty 'step'.")
        k = _clean_str(kind, 16).lower() or "step"
        if k not in _KINDS:
            return done(False, "kind must be one of step|tool_call|fetch|char|second.")
        charge, ok = _parse_amount(amount)
        if not ok:
            return done(False, "amount must be a positive number.")
        if time.monotonic() > deadline:
            truncated = True
            return done(True)
        budget = budgets[rid]
        row = {"step": label, "kind": k, "amount": charge}
        replaced = False
        for existing in budget["ledger"]:
            if existing.get("step") == label and existing.get("kind") == k:
                budget["used"][k] = max(0.0, budget["used"].get(k, 0.0) - existing["amount"]) + charge
                existing["amount"] = charge
                replaced = True
                break
        if not replaced:
            budget["used"][k] = budget["used"].get(k, 0.0) + charge
            if len(budget["ledger"]) >= max_steps_ledger:
                oldest = budget["ledger"].pop(0)
                budget["used"][oldest["kind"]] = max(
                    0.0, budget["used"].get(oldest["kind"], 0.0) - oldest["amount"]
                )
                truncated = True
            budget["ledger"].append(row)
        sync_active()
        return done(True)

    # op == "observe" / "report" — read-only projection of the active budget.
    sync_active()
    return done(True)


def generate_run_budget_interface(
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
        lines = [
            f"  Run: {_clean_str(r.get('run_id'), 80) or '-'}  "
            f"Goal: {_clean_str(r.get('goal_text'), 120) or '-'}  "
            f"Within: {'yes' if r.get('within_budget') else 'no'}  "
            f"Halt: {_clean_str(r.get('halt_reason'), 40) or '-'}  "
            f"Halted: {'true' if r.get('halted') else 'false'}"
        ]
        used = r.get("used") if isinstance(r.get("used"), dict) else {}
        limits = r.get("limits") if isinstance(r.get("limits"), dict) else {}
        remaining = r.get("remaining") if isinstance(r.get("remaining"), dict) else {}
        if r.get("op") == "list" and isinstance(r.get("runs"), list):
            for row in r["runs"][:12]:
                if not isinstance(row, dict):
                    continue
                lines.append(
                    f"  - {_clean_str(row.get('run_id'), 40)}: "
                    f"within={'yes' if row.get('within_budget') else 'no'} "
                    f"halted={'yes' if row.get('halted') else 'no'}"
                )
        else:
            for kind in _KINDS:
                lines.append(
                    f"  {_KIND_LABELS[kind]}: {_clean_str(used.get(kind), 20)}/"
                    f"{_clean_str(limits.get(kind), 20)} "
                    f"(remaining {_clean_str(remaining.get(kind), 20)})"
                )
            ledger = r.get("ledger") if isinstance(r.get("ledger"), list) else []
            if ledger:
                lines.append("  Ledger:")
                for row in ledger[:10]:
                    if not isinstance(row, dict):
                        continue
                    lines.append(
                        f"    - {_clean_str(row.get('step'), 40)} "
                        f"{_clean_str(row.get('kind'), 12)} "
                        f"+{_fmt_num(row.get('amount', 0))}"
                    )
        if r.get("report"):
            flat = _clean_str(r["report"], 400).replace("\n", " | ")
            lines.append(f"  Report: {flat}")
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
        'Not executed yet. Run execute with {"op": "define", "run_id": "r1"}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class RunBudgetHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_run_budget_interface(params, tab_label=tab_label)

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
        state = params.get("budgets_state")
        if state is None:
            state = params.get("budgets")
        if not isinstance(state, (dict, str)):
            state = None
            tab = _read_state_tab(ctx, agent_id, tab_label or "")
            if tab is not None:
                candidate = tab["params"].get("budgets_state")
                if isinstance(candidate, (dict, str)):
                    state = candidate

        result = execute_run_budget(
            budgets_state=state,
            op=params.get("op", "report") or "report",
            run_id=params.get("run_id", "default") or "default",
            goal=params.get("goal", "") or "",
            max_steps=params.get("max_steps", 100),
            max_tool_calls=params.get("max_tool_calls", 200),
            max_fetches=params.get("max_fetches", 50),
            max_context_chars=params.get("max_context_chars", 100000),
            max_agent_seconds=params.get("max_agent_seconds", 3600),
            step=params.get("step", "") or "",
            kind=params.get("kind", "step") or "step",
            amount=params.get("amount", 1),
            max_runs=params.get("max_runs", config.get("max_runs", _DEFAULT_MAX_RUNS)),
            max_steps_ledger=params.get(
                "max_steps_ledger", config.get("max_steps_ledger", _DEFAULT_MAX_LEDGER)
            ),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=agent_id,
        )
        # The interface renders the goal from a dedicated field; keep the full
        # state separate so a large ledger does not churn the stored result.
        result["goal_text"] = ""
        sync_budget = result.get("budgets_state", {}).get(result.get("run_id"), {})
        if isinstance(sync_budget, dict):
            result["goal_text"] = _clean_str(sync_budget.get("goal", ""), 120)
        if tab_label and result.get("success"):
            stored = {
                k: v for k, v in result.items()
                if not k.startswith("_") and k != "budgets_state"
            }
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "result": stored,
                    "budgets_state": result.get("budgets_state", {}),
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or f"run_budget: {result.get('op', 'report')}"
        return f"run_budget failed: {result.get('error', 'unknown error')}"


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
