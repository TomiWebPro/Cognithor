"""Per-agent tab-state recovery-policy engine for composed runs.

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
`define` stores a named policy per app_id/error_kind; `decide` resolves an
attempt against it and emits retry | fallback | skip | abort with a ready-to-paste
next_params sketch and a `_wait_seconds` backoff hint. Policies and attempt
counters live as a compact JSON string in this app's own tab, echoed via
_update_tabs (issue #115: no module global). Deterministic, no I/O, no writes,
no tab mutation outside this app.
"""
from __future__ import annotations

import json
import re
import time
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_text, truncate_lines
from core.app.app_manager import AppHandler

_DEFAULT_MAX_POLICIES = 12
_HARD_MAX_POLICIES = 30
_DEFAULT_MAX_CHARS = 400
_HARD_MAX_CHARS = 2000
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_INTERFACE_LINES = 50
_VALID_OPS = ("define", "decide", "list", "clear")
_VALID_EXHAUST = ("abort", "fallback", "skip")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _clean_str(value, max_chars: int = 120) -> str:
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


def _parse_object(raw, field: str):
    """Return (dict|None, error). Missing/empty is {}."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return {}, ""
    if isinstance(raw, dict):
        return dict(raw), ""
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None, f"{field} must be a JSON object."
        if not isinstance(parsed, dict):
            return None, f"{field} must be a JSON object."
        return parsed, ""
    return None, f"{field} must be a JSON object."


def _seed_mapping(value, hard_cap: int) -> dict:
    if isinstance(value, str):
        if not value.strip():
            return {}
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return {}
    if not isinstance(value, dict):
        return {}
    return dict(list(value.items())[:hard_cap])


def _seed_state(recovery_state=None, policies_state=None, attempts_state=None):
    combined = _seed_mapping(recovery_state, _HARD_MAX_POLICIES * 2) if recovery_state else {}
    policies = _seed_mapping(combined.get("policies"), _HARD_MAX_POLICIES) if "policies" in combined else {}
    attempts = _seed_mapping(combined.get("attempts"), _HARD_MAX_POLICIES * 4) if "attempts" in combined else {}
    if policies_state:
        policies = _seed_mapping(policies_state, _HARD_MAX_POLICIES)
    if attempts_state:
        attempts = _seed_mapping(attempts_state, _HARD_MAX_POLICIES * 4)
    last = combined.get("last") if isinstance(combined.get("last"), dict) else {}
    return {
        "policies": policies,
        "attempts": attempts,
        "last": last,
    }


def _state_str(state: dict) -> str:
    return _json_line(state, 20000)


def _capped_params(raw, max_chars: int):
    parsed, err = _parse_object(raw, "step_params_json")
    if err or parsed is None:
        return {}, False
    capped = {}
    for key, value in list(parsed.items())[:16]:
        name = _clean_str(key, 64)
        if name:
            capped[name] = _clean_str(value, max_chars)
    return capped, len(parsed) > 16


def _policy_rows(policies, max_policies: int, deadline: float):
    rows, truncated = [], False
    for key, rec in list(policies.items())[:max_policies]:
        if time.monotonic() > deadline:
            truncated = True
            break
        if not isinstance(rec, dict):
            continue
        rows.append({
            "policy_id": _clean_str(key, 80),
            "app_id": _clean_str(rec.get("app_id"), 64),
            "error_kind": _clean_str(rec.get("error_kind"), 64) or "*",
            "action": _clean_str(rec.get("on_exhaust"), 16) or "abort",
        })
    if len(policies) > len(rows):
        truncated = True
    return rows, truncated


def execute_failure_recovery(
    *,
    recovery_state=None,
    policies_state=None,
    attempts_state=None,
    op="decide",
    policy_id="",
    app_id="",
    error_kind="*",
    max_attempts=3,
    backoff_seconds=1,
    fallback_app="",
    fallback_params_json=None,
    on_exhaust="abort",
    step="",
    step_params_json=None,
    attempt=0,
    run_id="",
    run_log_error_kind="",
    run_log_attempt=0,
    max_policies=_DEFAULT_MAX_POLICIES,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=_DEFAULT_TIMEOUT,
    agent_id="",
) -> dict:
    max_policies = _clamp_int(max_policies, _DEFAULT_MAX_POLICIES, 1, _HARD_MAX_POLICIES)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    invalid_op = op not in _VALID_OPS
    op = op if not invalid_op else "decide"
    state = _seed_state(recovery_state, policies_state, attempts_state)
    policies = state["policies"]
    attempts = state["attempts"]
    truncated = False
    deadline = time.monotonic() + timeout_seconds
    app_id = _clean_str(app_id, 64)
    error_kind = _clean_str(error_kind, 64) or "*"
    fallback_app = _clean_str(fallback_app, 64)
    step = _clean_str(step, 80)
    pid = _clean_str(policy_id, 80)
    rows, t_rows = _policy_rows(policies, max_policies, deadline)
    truncated = truncated or t_rows

    def done(ok, err="", *, action="", next_params="", wait=0, attempt_n=0,
             max_attempts_n=0, reason="", matched="", rows_out=None):
        result = {
            "success": ok,
            "op": op,
            "action": action,
            "next_params": next_params,
            "wait_seconds": wait,
            "attempt": attempt_n,
            "max_attempts": max_attempts_n,
            "reason": reason,
            "matched_policy": matched,
            "policies": rows_out if rows_out is not None else rows,
            "truncated": truncated,
            "error": err,
            "policy_id": pid,
            "app_id": app_id,
            "agent_id": _clean_str(agent_id, 64),
            "recovery_state": _state_str(state),
            "past_action_summary": (
                f"failure_recovery: {app_id or '(none)'} -> {action or op} "
                f"attempt={attempt_n}/{max_attempts_n}"
            ) if ok else f"failure_recovery failed: {err}",
        }
        if wait > 0:
            result["_wait_seconds"] = wait
        return result

    if invalid_op:
        return done(False, "Unknown op; use define|decide|list|clear.")

    if op == "clear":
        if pid:
            policies.pop(pid, None)
        else:
            policies = {}
            state["policies"] = policies
        rows, _ = _policy_rows(policies, max_policies, deadline)
        return done(True)

    if op == "list":
        return done(True)

    if op == "define":
        if not app_id:
            return done(False, "op=define requires a non-empty 'app_id'.")
        exhaust = _clean_str(on_exhaust, 16) or "abort"
        if exhaust not in _VALID_EXHAUST:
            return done(False, "on_exhaust must be abort|fallback|skip.")
        fb, err = _parse_object(fallback_params_json, "fallback_params_json")
        if err or fb is None:
            return done(False, err or "fallback_params_json must be a JSON object.")
        capped_fb, t_fb = _capped_params(fb, max_chars)
        truncated = truncated or t_fb
        if not pid:
            pid = app_id if error_kind == "*" else f"{app_id}:{error_kind}"
        if pid not in policies and len(policies) >= max_policies:
            oldest = next(iter(policies))
            policies.pop(oldest, None)
            truncated = True
        policies[pid] = {
            "app_id": app_id,
            "error_kind": error_kind,
            "max_attempts": _clamp_int(max_attempts, 3, 1, 10),
            "backoff_seconds": _clamp_int(backoff_seconds, 1, 0, 3600),
            "fallback_app": fallback_app,
            "fallback_params": capped_fb,
            "on_exhaust": exhaust,
        }
        rows, _ = _policy_rows(policies, max_policies, deadline)
        return done(True, reason=f"defined policy '{pid}' for {app_id}/{error_kind}")

    # op == "decide"
    if not app_id:
        return done(False, "op=decide requires a non-empty 'app_id'.")
    step = step or app_id
    step_params, t_params = _capped_params(step_params_json, max_chars)
    truncated = truncated or t_params

    # Optional run_id -> merge allowlisted error_kind/attempt from a run_log row
    # (the caller reads that row through its injected context; no I/O here).
    if run_id:
        if run_log_error_kind and error_kind == "*":
            error_kind = _clean_str(run_log_error_kind, 64)
        if run_log_attempt and not _clamp_int(attempt, 0, 0, 10 ** 6):
            attempt = run_log_attempt

    explicit = _clamp_int(attempt, 0, 0, 10 ** 6)
    prior = _clamp_int(attempts.get(step, 0), 0, 0, 10 ** 6)
    if explicit > 0:
        attempt_n = explicit
        if attempt_n > prior:
            attempts[step] = attempt_n
    else:
        attempt_n = prior + 1
        attempts[step] = attempt_n

    # Match by policy *fields*, not dict key (policy_id may be any name):
    # exact error_kind wins, otherwise the app's '*' catch-all.
    policy = None
    matched = ""
    for key, candidate in policies.items():
        if not isinstance(candidate, dict) or candidate.get("app_id") != app_id:
            continue
        if (candidate.get("error_kind") or "*") == error_kind:
            policy, matched = candidate, key
            break
    if policy is None:
        for key, candidate in policies.items():
            if not isinstance(candidate, dict) or candidate.get("app_id") != app_id:
                continue
            if (candidate.get("error_kind") or "*") == "*":
                policy, matched = candidate, key
                break

    if policy is None:
        state["last"] = {"app_id": app_id, "action": "skip", "attempt": attempt_n,
                         "max_attempts": 1}
        return done(
            True, action="skip", reason="no policy matched — built-in default skip",
            matched="", attempt_n=attempt_n, max_attempts_n=1,
        )

    cap = _clamp_int(policy.get("max_attempts", 3), 3, 1, 10)
    backoff = _clamp_int(policy.get("backoff_seconds", 1), 1, 0, 3600)
    exhaust = _clean_str(policy.get("on_exhaust"), 16) or "abort"
    if exhaust not in _VALID_EXHAUST:
        exhaust = "abort"

    if attempt_n < cap:
        state["last"] = {"app_id": app_id, "action": "retry", "attempt": attempt_n,
                         "max_attempts": cap}
        return done(
            True, action="retry",
            next_params=_json_line({"app_id": app_id, "params": step_params}, max_chars * 4),
            wait=backoff, attempt_n=attempt_n, max_attempts_n=cap,
            reason=f"attempt {attempt_n}/{cap} — retry with backoff", matched=matched,
        )

    if exhaust == "fallback":
        fb_app = _clean_str(policy.get("fallback_app"), 64)
        if not fb_app:
            return done(False, f"policy '{matched}' has on_exhaust=fallback but no fallback_app.")
        fb_params = policy.get("fallback_params") if isinstance(policy.get("fallback_params"), dict) else {}
        state["last"] = {"app_id": app_id, "action": "fallback", "attempt": attempt_n,
                         "max_attempts": cap}
        return done(
            True, action="fallback",
            next_params=_json_line({"app_id": fb_app, "params": fb_params}, max_chars * 4),
            wait=backoff, attempt_n=attempt_n, max_attempts_n=cap,
            reason=f"attempt {attempt_n}/{cap} exhausted — fall back to {fb_app}", matched=matched,
        )
    if exhaust == "skip":
        state["last"] = {"app_id": app_id, "action": "skip", "attempt": attempt_n,
                         "max_attempts": cap}
        return done(
            True, action="skip", attempt_n=attempt_n, max_attempts_n=cap,
            reason=f"attempt {attempt_n}/{cap} exhausted — skip step", matched=matched,
        )
    state["last"] = {"app_id": app_id, "action": "abort", "attempt": attempt_n,
                     "max_attempts": cap}
    return done(
        True, action="abort", attempt_n=attempt_n, max_attempts_n=cap,
        reason=f"attempt {attempt_n}/{cap} exhausted — abort run", matched=matched,
    )


def generate_failure_recovery_interface(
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
    request_lines.append(f"  Op: {_clean_str(params.get('op') or res.get('op') or 'decide', 16)}")
    if params.get("app_id") or res.get("app_id"):
        request_lines.append(f"  App: {_clean_str(params.get('app_id') or res.get('app_id'), 64)}")

    def success_lines(r: dict):
        last = r.get("last") or {}
        lines = [
            f"  Policies: {len(r.get('policies', []))}  "
            f"Last: {_clean_str(last.get('app_id') or r.get('app_id'), 40)} -> "
            f"{_clean_str(last.get('action') or r.get('action') or r.get('op'), 12)} "
            f"(attempt {last.get('attempt', r.get('attempt', 0))}/{last.get('max_attempts', r.get('max_attempts', 0))})",
        ]
        for row in r.get("policies", [])[:10]:
            if not isinstance(row, dict):
                continue
            lines.append(
                f"  Policy {row.get('policy_id')}: {row.get('app_id')}/{row.get('error_kind')} "
                f"-> {row.get('action')}"
            )
        if r.get("action"):
            lines.append(f"  Decision: {r.get('action')} (matched={r.get('matched_policy') or '-'})")
            if r.get("next_params"):
                lines.append(f"  Next: {_clean_str(r.get('next_params'), 300)}")
            lines.append(f"  Wait: {r.get('wait_seconds', 0)}s")
        if r.get("reason"):
            lines.append(f"  Reason: {_clean_str(r.get('reason'), 300)}")
        if r.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "failure_recovery",
        tab_label,
        request_lines,
        res if res else None,
        success_lines,
        'Not executed yet. Run execute with {"op":"define","app_id":"patch_apply","max_attempts":2,"on_exhaust":"fallback","fallback_app":"read_from_file"} then {"op":"decide","app_id":"patch_apply","attempt":2}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class FailureRecoveryHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_failure_recovery_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        if not config and agent_id and ctx is not None:
            try:
                config = ctx.get_app_config(agent_id, "failure_recovery") or {}
            except Exception:
                config = {}
        if not isinstance(config, dict):
            config = {}

        seed = params.get("recovery_state")
        policies_seed = params.get("policies_state")
        attempts_seed = params.get("attempts_state")
        if not isinstance(seed, (dict, str)):
            seed = None
            for tab in _live_tabs(ctx, agent_id):
                if tab.get("app_id") == "failure_recovery" and (
                    not tab_label or tab.get("tab_label") == tab_label
                ):
                    candidate = tab["params"].get("recovery_state")
                    if isinstance(candidate, (dict, str)):
                        seed = candidate
                        break

        run_log_error_kind = ""
        run_log_attempt = 0
        run_id = _clean_str(params.get("run_id"), 80)
        if run_id:
            for tab in _live_tabs(ctx, agent_id):
                if tab.get("app_id") != "run_log":
                    continue
                res = tab["params"].get("result")
                if isinstance(res, dict) and _clean_str(res.get("run_id"), 80) == run_id:
                    run_log_error_kind = _clean_str(
                        res.get("error_kind") or res.get("error_class"), 64)
                    run_log_attempt = _clamp_int(res.get("attempt", 0), 0, 0, 10 ** 6)
                    break

        result = execute_failure_recovery(
            recovery_state=seed,
            policies_state=policies_seed if isinstance(policies_seed, (dict, str)) else None,
            attempts_state=attempts_seed if isinstance(attempts_seed, (dict, str)) else None,
            op=params.get("op", "decide") or "decide",
            policy_id=params.get("policy_id", "") or "",
            app_id=params.get("app_id", "") or "",
            error_kind=params.get("error_kind", "*") or "*",
            max_attempts=params.get("max_attempts", config.get("max_attempts", 3)),
            backoff_seconds=params.get("backoff_seconds", config.get("backoff_seconds", 1)),
            fallback_app=params.get("fallback_app", "") or "",
            fallback_params_json=params.get("fallback_params_json"),
            on_exhaust=params.get("on_exhaust", "abort") or "abort",
            step=params.get("step", "") or "",
            step_params_json=params.get("step_params_json"),
            attempt=params.get("attempt", 0),
            run_id=params.get("run_id", "") or "",
            run_log_error_kind=run_log_error_kind,
            run_log_attempt=run_log_attempt,
            max_policies=params.get("max_policies", config.get("max_policies", _DEFAULT_MAX_POLICIES)),
            max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=agent_id,
        )
        if tab_label and result.get("success"):
            stored = {
                k: v for k, v in result.items()
                if not k.startswith("_") and k != "recovery_state"
            }
            stored["last"] = _seed_state(result.get("recovery_state")).get("last", {})
            result["_update_tabs"] = [{
                "app_id": "failure_recovery",
                "tab_label": tab_label,
                "params": {
                    "result": stored,
                    "recovery_state": result.get("recovery_state", ""),
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "failure_recovery ran"
        return f"failure_recovery failed: {result.get('error', 'unknown error')}"


def _field(rec, name: str, default=None):
    if isinstance(rec, dict):
        return rec.get(name, default)
    try:
        if name in rec.keys():
            return rec[name]
    except Exception:
        pass
    return getattr(rec, name, default)


def _normalise_tab(rec, max_chars: int = 240) -> dict:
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
