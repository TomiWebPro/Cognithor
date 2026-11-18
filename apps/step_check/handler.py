"""Per-agent tab-state runtime per-step acceptance gate for composed runs.

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
`set` a named expectation {required:{key:type}, forbid?, non_empty?, rules?};
`check` an observed result JSON into a capped issues list, a passed/ready flag,
a validated binding, and ready-to-paste handoff_card / branch_gate / run_log
params (or a repair hint on failure). The expectation registry lives in an
explicit `expectations_state` param echoed to this tab via _update_tabs — the
tab is the single source of truth (issue #115), so no process-global dict is
used. No I/O, no execution, no mutation of another tab.
"""
from __future__ import annotations

import json
import re
import time
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_text, truncate_lines
from core.app.app_manager import AppHandler

_DEFAULT_MAX_EXPECTATIONS = 16
_HARD_MAX_EXPECTATIONS = 40
_DEFAULT_MAX_KEYS = 30
_HARD_MAX_KEYS = 100
_DEFAULT_MAX_ISSUES = 20
_HARD_MAX_ISSUES = 60
_DEFAULT_MAX_CHARS = 240
_HARD_MAX_CHARS = 1000
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_INTERFACE_LINES = 50
_VALID_OPS = ("set", "check", "list", "get", "clear")
_VALID_TYPES = frozenset({"string", "integer", "number", "boolean", "list", "object"})
_MAX_PATTERN_CHARS = 200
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
        text = value.replace("\r\n", "\n").replace("\r", "\n")
        out, was, _ = truncate_text(text, max_chars=max_chars, marker="...")
        return out, was or out != text
    out = _json_line(value, max_chars)
    return out, True


def _infer_type(value) -> str:
    # Booleans before ints (bool is a subclass of int in Python).
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "object"
    return "null"


def _type_ok(actual: str, expected: str) -> bool:
    if actual == expected:
        return True
    # number accepts int/float; integer does not accept float.
    if expected == "number" and actual in ("integer", "number"):
        return True
    return False


def _is_empty(value) -> bool:
    if value is None:
        return True
    if isinstance(value, str) and not value.strip():
        return True
    if isinstance(value, (list, dict)) and not value:
        return True
    return False


def _seed_expectations(value) -> dict:
    if isinstance(value, str):
        if not value.strip():
            return {}
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return {}
    if isinstance(value, dict):
        value = value.get("expectations", value)
    if not isinstance(value, dict):
        return {}
    out = {}
    for key, spec in value.items():
        name = _clean_str(key, 64)
        if not name or not isinstance(spec, dict):
            continue
        out[name] = _clean_expectation(spec)
    return out


def _clean_expectation(spec: dict) -> dict:
    required = {}
    raw_required = spec.get("required")
    if isinstance(raw_required, dict):
        for key, kind in list(raw_required.items())[:_HARD_MAX_KEYS]:
            k = _clean_str(key, 64)
            t = _clean_str(kind, 24).lower()
            if k and t in _VALID_TYPES:
                required[k] = t
    forbid = []
    if isinstance(spec.get("forbid"), list):
        for item in spec["forbid"][:_HARD_MAX_KEYS]:
            k = _clean_str(item, 64)
            if k and k not in forbid:
                forbid.append(k)
    non_empty = []
    if isinstance(spec.get("non_empty"), list):
        for item in spec["non_empty"][:_HARD_MAX_KEYS]:
            k = _clean_str(item, 64)
            if k and k not in non_empty:
                non_empty.append(k)
    rules = {}
    raw_rules = spec.get("rules")
    if isinstance(raw_rules, dict):
        for key, rule in list(raw_rules.items())[:_HARD_MAX_KEYS]:
            k = _clean_str(key, 64)
            if not k or not isinstance(rule, dict):
                continue
            clean = {}
            for bound in ("min", "max"):
                if bound in rule and rule[bound] is not None:
                    try:
                        clean[bound] = float(rule[bound])
                    except (TypeError, ValueError):
                        continue
            pattern = rule.get("pattern")
            if isinstance(pattern, str) and pattern:
                clean["pattern"] = pattern[:_MAX_PATTERN_CHARS]
            if clean:
                rules[k] = clean
    return {"required": required, "forbid": forbid, "non_empty": non_empty, "rules": rules}


def _parse_expectation(raw):
    parsed = _parse_obj(raw)
    if parsed is None or not isinstance(parsed.get("required"), dict) or not parsed["required"]:
        return None
    cleaned = _clean_expectation(parsed)
    if not cleaned["required"]:
        return None
    return cleaned


def _state_str(state: dict) -> str:
    return _json_line(state, 12000)


def execute_step_check(
    *,
    expectations_state=None,
    op="check",
    name="",
    expect_json="{}",
    result_json=None,
    context_json="{}",
    strict=True,
    max_expectations=_DEFAULT_MAX_EXPECTATIONS,
    max_keys=_DEFAULT_MAX_KEYS,
    max_issues=_DEFAULT_MAX_ISSUES,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=_DEFAULT_TIMEOUT,
    agent_id="",
) -> dict:
    max_expectations = _clamp_int(max_expectations, _DEFAULT_MAX_EXPECTATIONS, 1, _HARD_MAX_EXPECTATIONS)
    max_keys = _clamp_int(max_keys, _DEFAULT_MAX_KEYS, 1, _HARD_MAX_KEYS)
    max_issues = _clamp_int(max_issues, _DEFAULT_MAX_ISSUES, 1, _HARD_MAX_ISSUES)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    op = op if op in _VALID_OPS else "check"
    name = _clean_str(name, 64)
    agent_id = _clean_str(agent_id, 64)
    strict = bool(strict)
    truncated = False
    deadline = time.monotonic() + timeout_seconds

    state = _seed_expectations(expectations_state) if expectations_state else {}

    def done(ok, err="", *, checked=0, passed=False, ready=False, issues=None,
             binding=None, handoff=None, branch=None, log=None, repair="",
             expectations=None, expectation=None):
        result = {
            "success": ok,
            "op": op,
            "name": name,
            "checked_keys": checked,
            "passed": passed,
            "ready": ready,
            "issues": issues or [],
            "binding": binding or {},
            "handoff_params": handoff or {},
            "branch_params": branch or {},
            "log_params": log or {},
            "repair_hint": repair,
            "expectations": expectations or [],
            "expectation": expectation or {},
            "truncated": truncated,
            "error": err,
            "agent_id": agent_id,
            "expectations_state": _state_str(state),
            "past_action_summary": (
                f"step_check: {op} step={name!r} keys={checked} issues={len(issues or [])} "
                f"passed={passed} ready={ready}"
            ) if ok else f"step_check failed: {err}",
        }
        return result

    if op == "clear":
        if name and name in state:
            state.pop(name, None)
        else:
            state = {}
        return done(True)
    if op == "list":
        expectations = [
            {"name": n, "keys": list(spec.get("required", {}).keys())}
            for n, spec in state.items()
        ][:max_expectations]
        if len(state) > len(expectations):
            truncated = True
        return done(True, expectations=expectations)
    if op == "get":
        if not name:
            return done(False, "op=get requires a non-empty 'name'.")
        if name not in state:
            return done(False, f"Unknown expectation: {name}.")
        return done(True, expectation=state[name])

    if op == "set":
        if not name:
            return done(False, "op=set requires a non-empty 'name'.")
        spec = _parse_expectation(expect_json)
        if spec is None:
            return done(False, "expect_json must be an object with a non-empty {key:type} 'required' map.")
        for key, rule in spec["rules"].items():
            pattern = rule.get("pattern")
            if pattern:
                try:
                    re.compile(pattern)
                except re.error:
                    return done(False, f"Invalid regex pattern for key '{key}'.")
        if name not in state and len(state) >= max_expectations:
            truncated = True
        state[name] = spec
        return done(True)

    # op == "check"
    if not name:
        return done(False, "op=check requires a non-empty 'name'.")
    if name not in state:
        return done(False, f"Unknown expectation: {name}.")
    result = _parse_obj(result_json)
    if result is None:
        return done(False, "result_json must be a JSON object of the observed step result.")
    context = _parse_obj(context_json)
    if context is None:
        return done(False, "context_json must be a JSON object.")
    spec = state[name]
    required = spec["required"]
    forbid = set(spec["forbid"])
    non_empty = set(spec["non_empty"])
    rules = spec["rules"]

    issues = []
    binding = {}

    def add_issue(key, reason, expected="", actual=None):
        nonlocal truncated
        actual_text, was, _ = truncate_text(
            _json_line(actual, 200) if not isinstance(actual, str) else actual,
            max_chars=max_chars, marker="...",
        )
        issues.append({
            "key": _clean_str(key, 64),
            "reason": reason,
            "expected": _clean_str(expected, 40),
            "actual": actual_text,
        })
        truncated = truncated or was

    checked = 0
    if len(required) > max_keys:
        truncated = True
    for key, expected_type in list(required.items())[:max_keys]:
        if time.monotonic() > deadline:
            truncated = True
            break
        checked += 1
        if key not in result:
            add_issue(key, "missing", expected_type)
            continue
        value = result[key]
        actual_type = _infer_type(value)
        if not _type_ok(actual_type, expected_type):
            add_issue(key, "retyped", expected_type, actual_type)
            continue
        if key in non_empty and _is_empty(value):
            add_issue(key, "empty", expected_type, value)
            continue
        rule = rules.get(key)
        if rule:
            failed = False
            for bound in ("min", "max"):
                if bound not in rule:
                    continue
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    add_issue(key, "rule", f"{bound}={rule[bound]}", actual_type)
                    failed = True
                    break
                if bound == "min" and value < rule[bound]:
                    add_issue(key, "rule", f">={rule[bound]}", value)
                    failed = True
                    break
                if bound == "max" and value > rule[bound]:
                    add_issue(key, "rule", f"<={rule[bound]}", value)
                    failed = True
                    break
            if failed:
                continue
            pattern = rule.get("pattern")
            if pattern:
                text_value, was, _ = truncate_text(str(value), max_chars=max_chars, marker="...")
                truncated = truncated or was
                try:
                    matched = re.search(pattern, text_value) is not None
                except re.error:
                    matched = False
                if not matched:
                    add_issue(key, "rule", f"pattern={pattern}", text_value)
                    continue
        capped, was = _capped_value(value, max_chars)
        truncated = truncated or was
        binding[key] = capped

    for key in list(forbid)[:max_keys]:
        if time.monotonic() > deadline:
            truncated = True
            break
        if key in result:
            add_issue(key, "forbidden", "absent", result[key])

    if len(issues) > max_issues:
        truncated = True
        issues = issues[:max_issues]

    for key, value in context.items():
        capped, was = _capped_value(value, max_chars)
        truncated = truncated or was
        binding[_clean_str(key, 64)] = capped

    passed = not issues
    ready = passed if strict else True
    handoff = branch = log = {}
    repair = ""
    if ready:
        handoff = {"op": "capture", "name": name, "value": binding}
        branch = {"op": "eval", "name": name, "context": binding}
        log = {"op": "record", "step": name, "app_id": name, "status": "ok",
               "summary": f"{checked} keys checked"}
    else:
        top = issues[0]
        if top["reason"] == "missing":
            hint = (f"param_bridge: source_path='{top['key']}' -> '{top['key']}' "
                    f"(missing; plan_dryrun samples_json needs this field)")
        elif top["reason"] == "retyped":
            hint = (f"param_bridge: source_path='{top['key']}' -> '{top['key']}' "
                    f"coerce to {top['expected']} (got {top['actual']})")
        else:
            hint = f"param_bridge/plan_dryrun: fix '{top['key']}' ({top['reason']} expected={top['expected']})"
        repair, was, _ = truncate_text(hint, max_chars=max_chars, marker="...")
        truncated = truncated or was
    return done(True, checked=checked, passed=passed, ready=ready, issues=issues,
                binding=binding, handoff=handoff, branch=branch, log=log, repair=repair)


def generate_step_check_interface(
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
        request_lines.append(f"  Name: {_clean_str(params.get('name') or res.get('name'), 64)}")

    def success_lines(r: dict):
        lines = [
            f"  Step: {_clean_str(r.get('name'), 64)}  Keys: {r.get('checked_keys', 0)}  "
            f"Passed: {'yes' if r.get('passed') else 'no'}  Ready: {'yes' if r.get('ready') else 'no'}",
        ]
        for issue in r.get("issues", [])[:10]:
            if not isinstance(issue, dict):
                continue
            lines.append(f"  {issue.get('key')}: {issue.get('reason')} "
                         f"expected={issue.get('expected')} actual={issue.get('actual')}")
        if r.get("handoff_params"):
            lines.append(f"  Next: {_json_line(r['handoff_params'], 400)}")
        if r.get("repair_hint"):
            lines.append(f"  Repair: {r['repair_hint']}")
        if r.get("expectations"):
            lines.append(f"  Expectations: {len(r['expectations'])}")
        if r.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "step_check",
        tab_label,
        request_lines,
        res if res else None,
        success_lines,
        'Not executed yet. Run execute with {"op":"set","name":"fetch","expect_json":"{\\"required\\":{\\"success\\":\\"boolean\\",\\"status\\":\\"integer\\",\\"body\\":\\"string\\"}}"}',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class StepCheckHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_step_check_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        if not config and agent_id and ctx is not None:
            try:
                config = ctx.get_app_config(agent_id, "step_check") or {}
            except Exception:
                config = {}

        state = params.get("expectations_state")
        if not isinstance(state, (dict, str)):
            state = None
            for tab in _live_tabs(ctx, agent_id):
                if tab.get("app_id") == "step_check" and (
                    not tab_label or tab.get("tab_label") == tab_label
                ):
                    candidate = tab["params"].get("expectations_state")
                    if isinstance(candidate, (dict, str)):
                        state = candidate
                        break

        result = execute_step_check(
            expectations_state=state,
            op=params.get("op", "check") or "check",
            name=params.get("name", "") or "",
            expect_json=params.get("expect_json", "{}"),
            result_json=params.get("result_json"),
            context_json=params.get("context_json", "{}"),
            strict=params.get("strict", config.get("strict", True)),
            max_expectations=params.get("max_expectations", config.get("max_expectations", _DEFAULT_MAX_EXPECTATIONS)),
            max_keys=params.get("max_keys", config.get("max_keys", _DEFAULT_MAX_KEYS)),
            max_issues=params.get("max_issues", config.get("max_issues", _DEFAULT_MAX_ISSUES)),
            max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=agent_id,
        )
        if tab_label and result.get("success"):
            stored = {
                k: v for k, v in result.items()
                if not k.startswith("_") and k != "expectations_state"
            }
            result["_update_tabs"] = [{
                "app_id": "step_check",
                "tab_label": tab_label,
                "params": {
                    "result": stored,
                    "expectations_state": result.get("expectations_state", ""),
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "step_check ran"
        return f"step_check failed: {result.get('error', 'unknown error')}"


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
