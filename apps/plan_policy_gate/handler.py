"""Per-agent policy-enforcement gate for composed step lists.

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
`set` a named policy, `eval` a capped workflow/plan_validate step list (with an
optional effect_audit report and an optional app_depts map) into capped
allowed/confirm_required/denied/unknown rows, per-decision counts, a `permitted`
flag, denied/confirm id lists and ready-to-paste branch_gate / plan_validate /
change_scorecard params. The policy registry lives in an explicit
`policies_state` param echoed to this tab via `_update_tabs` — the tab is the
single source of truth (issue #115), so no process-global dict is used. It emits
params only — it never opens, runs or mutates another tab; no I/O at all.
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
_DEFAULT_MAX_CHARS = 200
_HARD_MAX_CHARS = 1000
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_INTERFACE_LINES = 50
_VALID_OPS = ("set", "eval", "list", "get", "forget", "clear")
_DECISIONS = ("allowed", "confirm_required", "denied", "unknown")
_VALID_EFFECTS = ("read_only", "guarded_write", "external_effect", "irreversible")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# Documented, advisory built-in risk table (matched on "app.op" first, then app).
_READONLY = {
    "fetch_url", "web_search", "html_to_text", "feed_reader", "pdf_reader",
    "csv_table", "read_from_file", "list_directory", "file_search",
    "memory_search", "code_grep", "code_outline",
}
_GUARDED = {
    "write_to_file", "edit_file", "patch_apply", "patch_apply.apply",
    "sqlite_query", "sqlite_query.exec", "python_sandbox", "python_sandbox.run",
    "git", "terminal", "terminal.run",
}
_EXTERNAL = {
    "notify", "notify.send", "notify.flush", "http_api", "http_api.call",
    "agent_mail", "agent_mail.send", "agent_chat", "agent_chat.send",
    "reminder.set", "cron_job.add",
}
_IRR = {
    "git.commit", "terminal.run", "python_sandbox.run", "python_sandbox.exec",
}
_CONFIRM_WRITES = {
    "write_to_file", "edit_file", "patch_apply", "patch_apply.apply",
    "git.commit", "terminal.run", "python_sandbox.run", "python_sandbox.exec",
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


def _parse_list(raw):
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


def _clean_policy(raw):
    """Return a normalized policy dict, or None when malformed."""
    parsed = _parse_obj(raw)
    if parsed is None:
        return None
    deny = []
    for item in parsed.get("deny_apps") or []:
        val = _clean_str(item, 64)
        if val and val not in deny:
            deny.append(val)
    confirm_apps = []
    for item in parsed.get("require_confirm_apps") or []:
        val = _clean_str(item, 64)
        if val and val not in confirm_apps:
            confirm_apps.append(val)
    depts = []
    for item in parsed.get("allow_depts") or []:
        val = _clean_str(item, 48).lower()
        if val and val not in depts:
            depts.append(val)
    max_ext = parsed.get("max_external_effects")
    if max_ext is not None and not isinstance(max_ext, bool):
        try:
            max_ext = max(0, min(100, int(max_ext)))
        except (TypeError, ValueError):
            return None
    else:
        max_ext = None
    return {
        "deny_apps": deny,
        "require_confirm_apps": confirm_apps,
        "allow_depts": depts,
        "max_external_effects": max_ext,
        "require_confirm_for_irreversible": parsed.get("require_confirm_for_irreversible") is True,
        "strict_unknown": parsed.get("strict_unknown") is True,
    }


def _seed_policies(value) -> dict:
    if isinstance(value, str):
        if not value.strip():
            return {}
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return {}
    if isinstance(value, dict):
        value = value.get("policies", value) if "policies" in value else value
    if not isinstance(value, dict):
        return {}
    out = {}
    for key, spec in value.items():
        name = _clean_str(key, 64)
        cleaned = _clean_policy(spec)
        if name and cleaned is not None:
            out[name] = cleaned
    return out


def _state_str(state: dict) -> str:
    return _json_line(state, 12000)


def _effect_for(app_id: str, step_op: str, confirm: bool) -> Optional[str]:
    """Return an effect class in _VALID_EFFECTS, or None when unclassified."""
    app_id = _clean_str(app_id, 64).lower()
    step_op = _clean_str(step_op, 64).lower()
    key = f"{app_id}.{step_op}" if step_op else app_id
    for candidate in (key, app_id):
        if not candidate:
            continue
        if candidate in _EXTERNAL:
            return "external_effect"
        if candidate in _IRR:
            if candidate in _CONFIRM_WRITES and confirm:
                return "guarded_write"
            return "irreversible"
        if candidate in _GUARDED:
            return "guarded_write"
        if candidate in _READONLY:
            return "read_only"
    return None


def _decide(app_id: str, step_op: str, effect, dept, policy: dict, external_count: int):
    """Return (decision, rule, reason) using the fixed priority order."""
    key = f"{app_id}.{step_op}" if step_op else app_id
    deny = set(policy["deny_apps"])
    confirm_apps = set(policy["require_confirm_apps"])
    allow_depts = policy["allow_depts"]
    max_ext = policy["max_external_effects"]

    # 1. explicit deny list
    if app_id in deny or key in deny:
        return "denied", "deny_apps", "matched deny_apps"
    # 2. department allowlist (only meaningful when a dept is known)
    if allow_depts:
        if not dept:
            return "unknown", "allow_depts", "dept unknown (allow_depts set)"
        if dept not in allow_depts:
            return "denied", "allow_depts", f"dept '{dept}' not in allow_depts"
    # 3. external-effect budget
    if effect == "external_effect" and max_ext is not None and external_count >= max_ext:
        return "denied", "max_external_effects", "external-effect budget exhausted"
    # 4. explicit confirm list
    if app_id in confirm_apps or key in confirm_apps:
        return "confirm_required", "require_confirm_apps", "matched require_confirm_apps"
    # 5. irreversible steps require confirmation
    if effect == "irreversible" and policy["require_confirm_for_irreversible"]:
        return "confirm_required", "require_confirm_for_irreversible", "irreversible step requires confirm"
    # 6. built-in risk table / unknown
    if effect == "read_only":
        return "allowed", "risk_table", "read-only app (no side effects assumed)"
    if effect == "guarded_write":
        return "allowed", "risk_table", "guarded write (confirm honored at app)"
    if effect == "external_effect":
        return "confirm_required", "risk_table", "external effect requires confirm"
    if effect == "irreversible":
        return "confirm_required", "risk_table", "irreversible step requires confirm"
    return "unknown", "risk_table", "app not in risk table"


def execute_plan_policy_gate(
    *,
    policies_state=None,
    op="eval",
    name="default",
    policy=None,
    steps=None,
    effects=None,
    app_depts=None,
    use_default=True,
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
    op = op if op in _VALID_OPS else "eval"
    name = _clean_str(name, 64) or ("default" if use_default else "")
    agent_id = _clean_str(agent_id, 64)
    truncated = False
    deadline = time.monotonic() + timeout_seconds
    state = _seed_policies(policies_state) if policies_state else {}

    def done(ok, err="", *, policy_id="", rows=None, counts=None, permitted=False,
             ready=False, denied=None, confirm=None, policies=None, pol=None,
             branch="", plan="", gate=""):
        return {
            "success": ok,
            "op": op,
            "policy_id": policy_id,
            "rows": rows or [],
            "counts": counts or {d: 0 for d in _DECISIONS},
            "permitted": permitted,
            "ready": ready,
            "denied": denied or [],
            "confirm": confirm or [],
            "policies": policies or [],
            "policy": pol or {},
            "branch_hint": branch,
            "plan_hint": plan,
            "gate_hint": gate,
            "truncated": truncated,
            "error": err,
            "agent_id": agent_id,
            "policies_state": _state_str(state),
            "past_action_summary": (
                f"plan_policy_gate: {op} -> steps={len(rows or [])} "
                f"denied={len(denied or [])} permitted={permitted}"
            ) if ok else f"plan_policy_gate failed: {err}",
        }

    if op == "clear":
        if name and name in state:
            state.pop(name, None)
        else:
            state = {}
        return done(True, policy_id=name)

    if op == "list":
        policies = [{"name": n, "deny_apps": p["deny_apps"], "allow_depts": p["allow_depts"]}
                    for n, p in state.items()][:max_rows]
        truncated = truncated or len(state) > len(policies)
        return done(True, policies=policies)

    if op == "get":
        if not name:
            return done(False, "op=get requires a non-empty 'name'.")
        if name not in state:
            return done(False, f"Unknown policy: {name}.")
        return done(True, policy_id=name, pol=state[name])

    if op == "forget":
        if not name:
            return done(False, "op=forget requires a non-empty 'name'.")
        if name not in state:
            return done(False, f"Unknown policy: {name}.")
        state.pop(name, None)
        return done(True, policy_id=name)

    if op == "set":
        if not name:
            return done(False, "op=set requires a non-empty 'name'.")
        cleaned = _clean_policy(policy)
        if cleaned is None:
            return done(False, "policy must be a JSON object of policy fields.")
        if name not in state and len(state) >= max_rows:
            truncated = True
        state[name] = cleaned
        return done(True, policy_id=name, pol=cleaned)

    # op == "eval"
    if not name or name not in state:
        return done(False, f"Unknown policy: {name}. Set it first with op=set.")
    active = state[name]
    raw = _parse_steps(steps)
    if raw is None:
        return done(False, "steps must be a list or a JSON string of a list.", policy_id=name)
    if not raw:
        return done(False, "No steps to evaluate (empty 'steps').", policy_id=name)
    effects_raw = _parse_list(effects)
    if effects_raw is None:
        return done(False, "effects must be a list or a JSON string of a list.", policy_id=name)
    depts_raw = _parse_obj(app_depts)
    if depts_raw is None:
        return done(False, "app_depts must be a JSON object.", policy_id=name)

    effect_map = {}
    for row in effects_raw:
        if not isinstance(row, dict):
            truncated = True
            continue
        label = _clean_str(row.get("label") or row.get("step"), 80)
        eff = _clean_str(row.get("effect"), 32)
        if label and eff in _VALID_EFFECTS:
            effect_map[label] = eff
    dept_map = {}
    for app, dept in depts_raw.items():
        dept_map[_clean_str(app, 64).lower()] = _clean_str(dept, 48).lower()

    if len(raw) > max_steps:
        raw = raw[:max_steps]
        truncated = True

    rows = []
    counts = {d: 0 for d in _DECISIONS}
    denied = []
    confirm = []
    external_count = 0
    labels_seen = set()

    for index, step in enumerate(raw):
        if time.monotonic() > deadline:
            truncated = True
            break
        if not isinstance(step, dict):
            truncated = True
            continue
        label = _clean_str(step.get("label") or step.get("step") or f"step{index + 1}", 80) or f"step{index + 1}"
        if label in labels_seen:
            return done(False, f"Duplicate step label: {label}.", policy_id=name)
        labels_seen.add(label)
        app_id = _clean_str(step.get("app_id"), 64)
        step_op = _clean_str(step.get("op"), 64)
        confirm_flag = step.get("params", {}).get("confirm") is True if isinstance(step.get("params"), dict) else step.get("confirm") is True

        effect = effect_map.get(label) or step.get("effect")
        if effect is not None:
            effect = _clean_str(effect, 32)
            if effect not in _VALID_EFFECTS:
                return done(False, f"Invalid effect for step '{label}': {effect!r}.", policy_id=name)
        else:
            effect = _effect_for(app_id, step_op, confirm_flag)

        dept = _clean_str(step.get("dept"), 48).lower() or dept_map.get(app_id.lower()) or dept_map.get(f"{app_id}.{step_op}".lower())
        decision, rule, reason = _decide(app_id, step_op, effect, dept, active, external_count)
        if effect == "external_effect":
            external_count += 1
        counts[decision] += 1
        ref = label or app_id
        if decision == "denied" and len(denied) < max_rows:
            denied.append(ref)
        if decision == "confirm_required" and len(confirm) < max_rows:
            confirm.append(ref)
        rows.append({
            "label": label,
            "app_id": app_id,
            "decision": decision,
            "rule": rule,
            "reason": _clean_str(reason, max_chars),
        })

    if not rows:
        return done(False, "No usable steps after validation.", policy_id=name)
    if len(rows) > max_rows:
        rows = rows[:max_rows]
        truncated = True
    if len(denied) > max_rows or len(confirm) > max_rows:
        truncated = True

    permitted = counts["denied"] == 0 and (not active["strict_unknown"] or counts["unknown"] == 0)
    ready = permitted and counts["confirm_required"] == 0 and counts["unknown"] == 0

    branch = {
        "op": "eval",
        "name": "plan_policy_verdict",
        "context": {
            "permitted": permitted,
            "ready": ready,
            "denied_count": counts["denied"],
            "confirm_count": counts["confirm_required"],
            "unknown_count": counts["unknown"],
        },
    }
    plan = {"steps": raw[:max_steps]}
    gate = {"op": "score", "results": {"plan_policy_gate": {"permitted": permitted, "safe": ready}}}

    return done(
        True,
        policy_id=name,
        rows=rows,
        counts=counts,
        permitted=permitted,
        ready=ready,
        denied=denied,
        confirm=confirm,
        branch=_json_line(branch, max_chars * 5),
        plan=_json_line(plan, max_chars * 8),
        gate=_json_line(gate, max_chars * 4),
    )


def generate_plan_policy_gate_interface(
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
    if params.get("name") or res.get("policy_id"):
        request_lines.append(f"  Policy: {_clean_str(params.get('name') or res.get('policy_id'), 64)}")

    def success_lines(r: dict):
        counts = r.get("counts", {}) or {}
        lines = [
            f"  Steps: {len(r.get('rows', []))}  "
            f"Allowed: {counts.get('allowed', 0)}  Confirm: {counts.get('confirm_required', 0)}  "
            f"Denied: {counts.get('denied', 0)}  Unknown: {counts.get('unknown', 0)}  "
            f"Permitted: {'yes' if r.get('permitted') else 'no'}  "
            f"Ready: {'yes' if r.get('ready') else 'no'}",
        ]
        for row in r.get("rows", [])[:30]:
            if not isinstance(row, dict):
                continue
            lines.append(
                f"  {row.get('decision', '?')} {row.get('label', '?')} "
                f"({row.get('app_id') or '-'}) - {row.get('reason', '')} [{row.get('rule', '?')}]"
            )
        if r.get("denied"):
            lines.append(f"  Denied: {', '.join(str(x) for x in r['denied'])}")
        if r.get("confirm"):
            lines.append(f"  Confirm: {', '.join(str(x) for x in r['confirm'])}")
        if r.get("policies"):
            lines.append(f"  Policies: {', '.join(str(p.get('name')) for p in r['policies'] if isinstance(p, dict))}")
        if r.get("policy"):
            lines.append(f"  Policy: {_json_line(r['policy'], 500)}")
        if r.get("branch_hint"):
            lines.append(f"  Next (branch_gate.eval): {r['branch_hint']}")
        if r.get("plan_hint"):
            lines.append(f"  Next (plan_validate): {r['plan_hint']}")
        if r.get("gate_hint"):
            lines.append(f"  Next (change_scorecard): {r['gate_hint']}")
        if r.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "plan_policy_gate",
        tab_label,
        request_lines,
        res if res else None,
        success_lines,
        'Not executed yet. Run execute with {"op":"set","name":"default","policy":{...}} then {"steps":[...]}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class PlanPolicyGateHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_plan_policy_gate_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        if not config and agent_id and ctx is not None:
            try:
                config = ctx.get_app_config(agent_id, "plan_policy_gate") or {}
            except Exception:
                config = {}

        state = params.get("policies_state")
        if not isinstance(state, (dict, str)):
            state = None
            for tab in _live_tabs(ctx, agent_id):
                if tab.get("app_id") == "plan_policy_gate" and (
                    not tab_label or tab.get("tab_label") == tab_label
                ):
                    candidate = tab["params"].get("policies_state")
                    if isinstance(candidate, (dict, str)):
                        state = candidate
                        break

        result = execute_plan_policy_gate(
            policies_state=state,
            op=params.get("op", "eval") or "eval",
            name=params.get("name", "default") or "default",
            policy=params.get("policy", {}),
            steps=params.get("steps"),
            effects=params.get("effects", []),
            app_depts=params.get("app_depts", {}),
            use_default=params.get("use_default", True),
            max_steps=params.get("max_steps", config.get("max_steps", _DEFAULT_MAX_STEPS)),
            max_rows=params.get("max_rows", config.get("max_rows", _DEFAULT_MAX_ROWS)),
            max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=agent_id,
        )
        if tab_label and result.get("success"):
            stored = {
                k: v for k, v in result.items()
                if not k.startswith("_") and k != "policies_state"
            }
            result["_update_tabs"] = [{
                "app_id": "plan_policy_gate",
                "tab_label": tab_label,
                "params": {
                    "result": stored,
                    "policies_state": result.get("policies_state", ""),
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "plan_policy_gate ran"
        return f"plan_policy_gate failed: {result.get('error', 'unknown error')}"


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
