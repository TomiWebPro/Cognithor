"""Read-only, deterministic whole-plan data-flow rehearsal.

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
Walk a workflow/plan_validate step list, expand {{label.field}} tokens from
sample/produced values, type-check resolved params and emit a capped per-step
trace, dry_ok, first_failure, issues and a workflow_params sketch when clean.
Stateless (like plan_validate): the result is echoed into this app's own tab via
_update_tabs so a human can read it; no process-global state (issue #115).
No I/O, no execution, no tab opening, no mutation of another tab.
"""
from __future__ import annotations

import json
import re
import time
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_text, truncate_lines
from core.app.app_manager import AppHandler

_DEFAULT_MAX_STEPS = 12
_HARD_MAX_STEPS = 30
_DEFAULT_MAX_ISSUES = 20
_HARD_MAX_ISSUES = 40
_DEFAULT_MAX_CHARS = 4000
_HARD_MAX_CHARS = 20000
_DEFAULT_MAX_VALUE_CHARS = 80
_HARD_MAX_VALUE_CHARS = 200
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_INTERFACE_LINES = 50
_TOKEN_RE = re.compile(r"\{\{\s*([A-Za-z0-9_.-]+)\s*\}\}")
_MAX_TOKENS_PER_VALUE = 20
_PLACEHOLDER = "__placeholder__"
_TYPE_ALIAS = {"int": "integer", "float": "number", "bool": "boolean",
               "str": "string", "dict": "object", "none": "null"}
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


def _parse_steps(raw, max_chars: int):
    """Return (steps, ok, truncated). Accepts a list or a JSON list string."""
    if isinstance(raw, list):
        return list(raw), True, False
    if isinstance(raw, str) and raw.strip():
        truncated = len(raw) > max_chars
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None, False, truncated
        if not isinstance(parsed, list):
            return None, False, truncated
        return parsed, True, truncated
    return None, False, False


def _infer_type(value) -> str:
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


def _is_placeholder(value) -> bool:
    return isinstance(value, dict) and value.get(_PLACEHOLDER) is True


def _placeholder(kind) -> dict:
    return {_PLACEHOLDER: True, "t": str(kind)}


def _canon_type(kind) -> str:
    k = str(kind).strip().lower()
    return _TYPE_ALIAS.get(k, k)


def _type_compat(actual: str, declared: str) -> bool:
    actual, declared = _canon_type(actual), _canon_type(declared)
    if actual == declared:
        return True
    return declared == "number" and actual == "integer"


def _type_matches(value, declared) -> bool:
    if _is_placeholder(value):
        return _type_compat(value.get("t", ""), declared)
    return _type_compat(_infer_type(value), declared)


def _display(value, max_chars: int) -> str:
    if _is_placeholder(value):
        text = "<%s>" % _canon_type(value.get("t", ""))
    elif isinstance(value, str):
        text = value
    else:
        text = _json_line(value, max_chars * 2)
    text, was, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text


def _expand_text(text, known: dict, seen: set, cap: int):
    """Return (expanded, resolved_pairs, unresolved_tokens, truncated)."""
    out, last = [], 0
    resolved_pairs, unresolved = [], []
    truncated = False
    count = 0
    for match in _TOKEN_RE.finditer(text):
        if count >= _MAX_TOKENS_PER_VALUE:
            truncated = True
            break
        count += 1
        core = match.group(1)
        if "." not in core:
            out.append(text[last:match.end()])
            last = match.end()
            continue
        label, field = core.split(".", 1)
        token = "{{%s.%s}}" % (label, field)
        if label in seen and field in known.get(label, {}):
            value = known[label][field]
            out.append(text[last:match.start()])
            out.append(_display(value, cap))
            last = match.end()
            resolved_pairs.append((token, value))
        else:
            out.append(text[last:match.end()])
            last = match.end()
            unresolved.append(token)
    out.append(text[last:])
    return "".join(out), resolved_pairs, unresolved, truncated


def execute_plan_dryrun(
    *,
    steps=None,
    samples_json=None,
    produces_json=None,
    schema_json=None,
    strict=True,
    max_steps=_DEFAULT_MAX_STEPS,
    max_issues=_DEFAULT_MAX_ISSUES,
    max_chars=_DEFAULT_MAX_CHARS,
    max_value_chars=_DEFAULT_MAX_VALUE_CHARS,
    timeout_seconds=_DEFAULT_TIMEOUT,
    agent_id="",
) -> dict:
    max_steps = _clamp_int(max_steps, _DEFAULT_MAX_STEPS, 1, _HARD_MAX_STEPS)
    max_issues = _clamp_int(max_issues, _DEFAULT_MAX_ISSUES, 1, _HARD_MAX_ISSUES)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    max_value_chars = _clamp_int(max_value_chars, _DEFAULT_MAX_VALUE_CHARS, 1, _HARD_MAX_VALUE_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    strict = bool(strict)
    agent_id = _clean_str(agent_id, 64)

    parsed, ok, truncated = _parse_steps(steps, max_chars)
    if not ok:
        return _done(False, agent_id, truncated, err="steps must be a JSON list of step objects.")

    samples = _parse_obj(samples_json)
    produces = _parse_obj(produces_json)
    schema = _parse_obj(schema_json)
    if samples is None:
        return _done(False, agent_id, truncated, err="samples_json must be a JSON object.")
    if produces is None:
        return _done(False, agent_id, truncated, err="produces_json must be a JSON object.")
    if schema is None:
        return _done(False, agent_id, truncated, err="schema_json must be a JSON object.")

    # Each step must be a dict with a string app_id (clean error otherwise).
    for entry in parsed:
        if not isinstance(entry, dict) or not isinstance(entry.get("app_id"), str) or not entry["app_id"].strip():
            return _done(False, agent_id, truncated,
                         err="Every step must be an object with a non-empty string app_id.")

    if len(parsed) > max_steps:
        truncated = True
        parsed = parsed[:max_steps]

    # Known-value universe: concrete samples win, typed placeholders fill gaps.
    known: dict = {}
    for label, fields in samples.items():
        if isinstance(fields, dict):
            known.setdefault(str(label), {}).update(fields)
    for label, fields in produces.items():
        if isinstance(fields, dict):
            bucket = known.setdefault(str(label), {})
            for field, kind in fields.items():
                if field not in bucket:
                    bucket[field] = _placeholder(kind)

    deadline = time.monotonic() + timeout_seconds
    issues: list = []
    trace: list = []
    seen: set = set()
    resolved_count = 0
    first_failure = 0

    for idx, entry in enumerate(parsed, 1):
        if time.monotonic() > deadline:
            truncated = True
            break
        app_id_val = _clean_str(entry.get("app_id"), 64)
        raw_params = entry.get("params")
        raw_params = raw_params if isinstance(raw_params, dict) else {}
        resolved_params: dict = {}
        effective: dict = {}
        eff_token: dict = {}
        step_issue_reasons: list = []

        def record(param, token, reason):
            row = {
                "step": idx,
                "app_id": app_id_val,
                "param": param,
                "token": token,
                "reason": reason,
                "severity": "error" if strict else "warning",
            }
            step_issue_reasons.append("%s: %s" % (param or token or "?", reason))
            if len(issues) < max_issues:
                issues.append(row)
            else:
                nonlocal_truncated[0] = True

        nonlocal_truncated = [truncated]

        for key, value in raw_params.items():
            name = _clean_str(key, 80)
            if isinstance(value, str):
                expanded, pairs, unresolved, t = _expand_text(value, known, seen, max_value_chars)
                nonlocal_truncated[0] = nonlocal_truncated[0] or t
                resolved_params[name] = _display(expanded, max_value_chars)
                if pairs:
                    effective[name], eff_token[name] = pairs[0][1], pairs[0][0]
                    resolved_count += len(pairs)
                else:
                    effective[name] = expanded  # plain literal string, type-check it too
                for token in unresolved:
                    record(name, token, "%s not produced by any earlier step" % token.strip("{}"))
            else:
                resolved_params[name] = _display(value, max_value_chars)
                effective[name] = value

        schema_for = schema.get(app_id_val)
        if isinstance(schema_for, dict):
            for pname, declared in schema_for.items():
                name = _clean_str(pname, 80)
                if name in effective and not _type_matches(effective[name], declared):
                    got = _infer_type(effective[name]) if not _is_placeholder(effective[name]) \
                        else _canon_type(effective[name].get("t", ""))
                    record(name, eff_token.get(name, ""),
                           "expected %s got %s" % (_canon_type(declared), got))

        truncated = nonlocal_truncated[0]
        if first_failure == 0 and any(r["step"] == idx and r["severity"] == "error" for r in issues):
            first_failure = idx
        trace.append({
            "step": idx,
            "app_id": app_id_val,
            "resolved_params": resolved_params,
            "resolved": sorted({r["token"] for r in issues if r["step"] == idx and r["token"]}),
            "issues": step_issue_reasons[:max_issues],
        })
        label = entry.get("tab_label")
        if isinstance(label, str) and label.strip():
            seen.add(label.strip())

    dry_ok = not any(r.get("severity") == "error" for r in issues)
    workflow_params = _json_line({"steps": parsed}, max_chars * 8) if dry_ok else ""
    return _done(True, agent_id, truncated, dry_ok=dry_ok, step_count=len(trace),
                 resolved_count=resolved_count, issues=issues, trace=trace,
                 first_failure=first_failure, workflow_params=workflow_params)


def _done(ok, agent_id, truncated, *, err="", dry_ok=False, step_count=0,
          resolved_count=0, issues=None, trace=None, first_failure=0,
          workflow_params="") -> dict:
    issues = issues or []
    trace = trace or []
    return {
        "success": ok,
        "dry_ok": bool(dry_ok) if ok else False,
        "step_count": step_count,
        "resolved_count": resolved_count,
        "issue_count": len(issues),
        "trace": trace,
        "issues": issues,
        "first_failure": first_failure,
        "workflow_params": workflow_params,
        "truncated": truncated,
        "error": err,
        "agent_id": agent_id,
        "past_action_summary": (
            f"plan_dryrun: dry_ok={'yes' if dry_ok else 'no'} steps={step_count} "
            f"resolved={resolved_count} issues={len(issues)}"
        ) if ok else f"plan_dryrun failed: {err}",
    }


def generate_plan_dryrun_interface(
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

    def success_lines(r: dict):
        lines = [
            f"  Steps: {r.get('step_count', 0)}  Resolved: {r.get('resolved_count', 0)}  "
            f"Dry OK: {'yes' if r.get('dry_ok') else 'no'}  First failure: {r.get('first_failure', 0)}",
        ]
        for row in r.get("trace", [])[:12]:
            if isinstance(row, dict):
                sketch = _json_line(row.get("resolved_params", {}), 300)
                lines.append(f"  step {row.get('step')} {row.get('app_id')}: {sketch}")
        for row in r.get("issues", [])[:12]:
            if isinstance(row, dict):
                lines.append(f"  issue: s{row.get('step')} {row.get('param') or row.get('token')} — {row.get('reason')}")
        if r.get("workflow_params"):
            lines.append(f"  Workflow: {r['workflow_params']}")
        if r.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "plan_dryrun",
        tab_label,
        request_lines,
        res if res else None,
        success_lines,
        'Not executed yet. Run execute with {"steps":"[{\\"app_id\\":\\"fetch_url\\",\\"tab_label\\":\\"page\\",\\"params\\":{\\"url\\":\\"https://example.com\\"}},{\\"app_id\\":\\"html_to_text\\",\\"params\\":{\\"text\\":\\"{{page.body}}\\"}}]", "samples_json":"{\\"page\\":{\\"body\\":\\"hello\\"}}"}',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class PlanDryrunHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_plan_dryrun_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        if not config and agent_id and ctx is not None:
            try:
                config = ctx.get_app_config(agent_id, "plan_dryrun") or {}
            except Exception:
                config = {}

        result = execute_plan_dryrun(
            steps=params.get("steps"),
            samples_json=params.get("samples_json", "{}"),
            produces_json=params.get("produces_json", "{}"),
            schema_json=params.get("schema_json", "{}"),
            strict=params.get("strict", True),
            max_steps=params.get("max_steps", config.get("max_steps", _DEFAULT_MAX_STEPS)),
            max_issues=params.get("max_issues", config.get("max_issues", _DEFAULT_MAX_ISSUES)),
            max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
            max_value_chars=params.get("max_value_chars", _DEFAULT_MAX_VALUE_CHARS),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=agent_id,
        )
        if tab_label:
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [{
                "app_id": "plan_dryrun",
                "tab_label": tab_label,
                "params": {"result": stored, "agent_id": agent_id},
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "plan_dryrun ran"
        return f"plan_dryrun failed: {result.get('error', 'unknown error')}"
