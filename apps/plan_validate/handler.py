"""Read-only pre-flight validator for recipe/workflow step lists.

Extension-only: imports are limited to AppHandler + apps._lib.*. This app
inspects an explicit {app_id, tab_label?, params?} step list — it never runs
it, touches the filesystem, opens tabs, or makes network calls. All output is
bounded and tab-readable (JSON/capped text). No process-global state.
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
_DEFAULT_MAX_ISSUES = 12
_HARD_MAX_ISSUES = 30
_DEFAULT_MAX_CHARS = 4000
_HARD_MAX_CHARS = 20000
_VALUE_CHARS = 300
_INTERFACE_LINES = 50
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_REF_RE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
_TYPE_MAP = {
    "string": str, "integer": int, "boolean": bool,
    "list": list, "object": dict,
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


def _as_list(raw):
    if isinstance(raw, list):
        return list(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return list(parsed) if isinstance(parsed, list) else None
    return []


def _type_ok(value, want) -> bool:
    name = str(want).strip().lower()
    if name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if name == "boolean":
        return isinstance(value, bool)
    cls = _TYPE_MAP.get(name)
    return isinstance(value, cls) if cls else True


def _ref_name(token: str) -> str:
    text = token.strip()
    if ":" in text:  # e.g. "card:hits" -> "hits"
        text = text.split(":", 1)[1]
    return text.strip()


def _walk_refs(value):
    """Yield (json_path, string_value) for every string in a params dict."""
    if isinstance(value, dict):
        for key, sub in value.items():
            yield from _walk_refs(sub)
    elif isinstance(value, list):
        for sub in value:
            yield from _walk_refs(sub)
    elif isinstance(value, str):
        yield value


def execute_plan_validate(
    *,
    steps=None,
    known_apps=None,
    param_schema=None,
    strict=True,
    max_steps=_DEFAULT_MAX_STEPS,
    max_issues=_DEFAULT_MAX_ISSUES,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=5,
    agent_id="",
) -> dict:
    max_steps = _clamp_int(max_steps, _DEFAULT_MAX_STEPS, 1, _HARD_MAX_STEPS)
    max_issues = _clamp_int(max_issues, _DEFAULT_MAX_ISSUES, 1, _HARD_MAX_ISSUES)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, 5, 1, 30)
    deadline = time.monotonic() + timeout_seconds
    truncated = False

    def done(ok, err="", valid=False, issues=None, step_count=0,
             normalized=None, workflow_params=""):
        return {
            "success": ok,
            "valid": bool(valid) if ok else False,
            "issues": issues or [],
            "issue_count": len(issues or []),
            "step_count": step_count,
            "normalized_steps": normalized or [],
            "workflow_params": workflow_params,
            "error": err,
            "truncated": truncated,
            "agent_id": agent_id,
            "past_action_summary": (
                f"plan_validate: valid={valid} steps={step_count} issues={len(issues or [])}"
                + (" (truncated)" if truncated else "")
            ) if ok else f"plan_validate failed: {err}",
        }

    # 1. Parse the step list.
    if isinstance(steps, str):
        raw = steps.strip()
        if not raw:
            return done(False, "'steps' is empty.")
        if len(raw) > max_chars:
            truncated = True
            raw = raw[:max_chars]
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError) as exc:
            return done(False, f"malformed steps JSON: {exc}")
    elif isinstance(steps, list):
        parsed = list(steps)
    else:
        return done(False, "'steps' must be a JSON string or a list.")

    if not isinstance(parsed, list):
        return done(False, "'steps' must decode to a list.")
    if not parsed:
        return done(False, "'steps' list is empty.")

    entry_count = len(parsed)
    if entry_count > max_steps:
        parsed = parsed[:max_steps]
        truncated = True
    for entry in parsed:
        if not isinstance(entry, dict):
            return done(False, "each step must be a {app_id, tab_label?, params?} object.")
        if not isinstance(entry.get("app_id"), str) or not entry["app_id"].strip():
            return done(False, "each step requires a non-empty string 'app_id'.")

    allowed = _as_list(known_apps)
    allowed = set(str(a) for a in allowed) if allowed else None
    schema = _parse_obj(param_schema) or {}
    strict = bool(strict)
    issues = []
    normalized = []
    produced_labels = set()
    prev_key = None

    for index, step in enumerate(parsed):
        if time.monotonic() > deadline:
            truncated = True
            break
        app_id = step["app_id"].strip()
        tab_label = _clean_str(step.get("tab_label"), 80)
        params = step.get("params", {}) if isinstance(step.get("params"), dict) else step.get("params", {})
        issue = False

        # (1) app_id allowlist
        if allowed is not None and app_id not in allowed:
            issues.append({
                "step": index,
                "severity": "error" if strict else "warning",
                "app_id": app_id,
                "reason": f"unknown_app: {app_id!r} is not in known_apps",
            })
            issue = True

        # (2) param shape / types
        if not isinstance(params, dict):
            issues.append({
                "step": index,
                "severity": "error" if strict else "warning",
                "app_id": app_id,
                "reason": "bad_param: 'params' must be an object",
            })
            issue = True
            params = {}
        else:
            expectation = schema.get(app_id, {})
            if isinstance(expectation, dict):
                for pname, want in expectation.items():
                    if pname in params and not _type_ok(params[pname], want):
                        issues.append({
                            "step": index,
                            "severity": "error" if strict else "warning",
                            "app_id": app_id,
                            "reason": f"bad_param: {pname!r} should be {want}",
                        })
                        issue = True

        # (3) unbound {{reference}} to a tab_label no earlier step produced
        for text_value in _walk_refs(params):
            for token in _REF_RE.findall(text_value):
                name = _ref_name(token)
                if name and name not in produced_labels:
                    issues.append({
                        "step": index,
                        "severity": "warning",
                        "app_id": app_id,
                        "reason": f"unbound_ref: {{{{{token}}}}} has no earlier tab_label {name!r}",
                    })
                    issue = True

        # (4) redundant consecutive step (same app_id and same tab_label)
        key = (app_id, tab_label)
        if prev_key is not None and key == prev_key:
            issues.append({
                "step": index,
                "severity": "warning",
                "app_id": app_id,
                "reason": "redundant_step: identical to the immediately previous step",
            })
            issue = True
        prev_key = key

        # Track this step's produced label for *later* steps.
        if tab_label:
            produced_labels.add(tab_label)

        clean_params = {}
        for pname, value in params.items():
            capped, was_trunc = _capped_value(value, _VALUE_CHARS)
            clean_params[_clean_str(pname, 64)] = capped
            truncated = truncated or was_trunc
        norm = {"app_id": app_id}
        if tab_label:
            norm["tab_label"] = tab_label
        if clean_params:
            norm["params"] = clean_params
        normalized.append(norm)

    if len(issues) > max_issues:
        issues = issues[:max_issues]
        truncated = True
    valid = not any(i["severity"] == "error" for i in issues)
    workflow_params = ""
    if valid:
        workflow_params, was_trunc, _ = truncate_text(
            json.dumps({"steps": normalized}, ensure_ascii=False, separators=(",", ":")),
            max_chars=max_chars, marker="...",
        )
        truncated = truncated or was_trunc

    return done(True, valid=valid, issues=issues, step_count=len(normalized),
                normalized=normalized, workflow_params=workflow_params)


def generate_plan_validate_interface(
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

    def success_lines(res: dict):
        lines = [
            f"  Valid: {res.get('valid')}  Steps: {res.get('step_count', 0)}  Issues: {res.get('issue_count', 0)}",
        ]
        for issue in res.get("issues", [])[:14]:
            lines.append(
                f"  step[{issue.get('step')}] {issue.get('severity')} "
                f"{issue.get('app_id')}: {issue.get('reason')}"
            )
        if res.get("workflow_params"):
            lines.append("  workflow_params (paste into workflow(recipe=custom)):")
            lines.append(f"  {res['workflow_params']}")
        if res.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "plan_validate",
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Run execute with {"steps": "[{\\"app_id\\": \\"file_search\\", \\"params\\": {}}]", "known_apps": [...]} .',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=12000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class PlanValidateHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_plan_validate_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}

        result = execute_plan_validate(
            steps=params.get("steps"),
            known_apps=params.get("known_apps"),
            param_schema=params.get("param_schema"),
            strict=params.get("strict", True),
            max_steps=params.get("max_steps", config.get("max_steps", _DEFAULT_MAX_STEPS)),
            max_issues=params.get("max_issues", config.get("max_issues", _DEFAULT_MAX_ISSUES)),
            max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
            timeout_seconds=params.get("timeout_seconds", 5),
            agent_id=agent_id,
        )
        if tab_label and result.get("success"):
            result["_update_tabs"] = [{
                "app_id": "plan_validate",
                "tab_label": tab_label,
                "params": {"result": result, "agent_id": agent_id},
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "plan_validate ran"
        return f"plan_validate failed: {result.get('error', 'unknown error')}"
