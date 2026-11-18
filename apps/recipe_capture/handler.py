"""Deterministic, read-only run -> recipe synthesizer for composed runs.

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
From a run_log-shaped report (plus optional handoff values / contract shapes),
build a recipe_book-shaped step list, tokenize recovered params that came from
an earlier step into {{label.field}} refs, report gaps, and emit ready-to-paste
recipe_book.save / plan_validate params. The last capture is echoed into this
app's own tab via `_update_tabs` so the tab is the source of truth (issue #115).
No filesystem/network/shell I/O, no execution, no recipe saved by this app.
"""
from __future__ import annotations

import json
import re
import time
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_text, truncate_lines
from core.app.app_manager import AppHandler

_DEFAULT_MAX_STEPS = 8
_HARD_MAX_STEPS = 12
_DEFAULT_MAX_CHARS = 300
_HARD_MAX_CHARS = 1000
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_INTERFACE_LINES = 50
_VALID_OPS = ("capture", "clear")
_VALID_MODES = ("tokenize", "literal", "both")
_OK_STATUSES = {"ok", "success", "done", "passed", "true", "1"}
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_KV_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_.-]*)\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s,;]+)")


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


def _parse_obj(raw):
    """Parse a dict-or-JSON-string param into a dict (empty on malformed/missing)."""
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return {}
        return dict(parsed) if isinstance(parsed, dict) else {}
    return {}


def _parse_report(raw):
    """Return (steps, goal) from a run_log-shaped object/JSON string, or (None, '') on error."""
    report = _parse_obj(raw)
    if not report:
        return None, ""
    steps = report.get("steps")
    if isinstance(steps, str):
        try:
            steps = json.loads(steps)
        except (ValueError, TypeError):
            return None, ""
    if not isinstance(steps, list):
        return None, ""
    return steps, _clean_str(report.get("goal"), 240)


def _json_line(obj, max_chars: int) -> str:
    try:
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        text = str(obj)
    text, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text


def _extract_kv(summary: str, max_chars: int):
    """Extract capped literal key=value fragments from a run step summary."""
    out = []
    for match in _KV_RE.finditer(summary or ""):
        key = _clean_str(match.group(1), 64)
        raw = match.group(2)
        if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ("'", '"'):
            raw = raw[1:-1]
        value = _clean_str(raw, max_chars)
        if key and value:
            out.append((key, value))
    return out


def _is_ok(status) -> bool:
    if status is True:
        return True
    if status is None or status is False:
        return False
    return str(status).strip().lower() in _OK_STATUSES


def execute_recipe_capture(
    *,
    run_json=None,
    handoff_json=None,
    contract_json=None,
    op="capture",
    name="captured",
    title="",
    param_mode="tokenize",
    only_ok=True,
    max_steps=_DEFAULT_MAX_STEPS,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=_DEFAULT_TIMEOUT,
    agent_id="",
) -> dict:
    max_steps = _clamp_int(max_steps, _DEFAULT_MAX_STEPS, 1, _HARD_MAX_STEPS)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    op = op or "capture"
    name = _clean_str(name, 80)
    title = _clean_str(title, 240)
    param_mode = param_mode if param_mode in _VALID_MODES else "tokenize"
    agent_id = _clean_str(agent_id, 64)
    deadline = time.monotonic() + timeout_seconds
    truncated = False

    def done(ok, err="", *, steps=None, tokens=None, gaps=None, goal=""):
        steps = steps or []
        tokens = tokens or []
        gaps = gaps or []
        return {
            "success": ok,
            "op": op,
            "name": name,
            "title": title,
            "goal": goal,
            "step_count": len(steps),
            "token_count": len(tokens),
            "steps": steps,
            "tokens": tokens,
            "gaps": gaps,
            "recipe_json": "",
            "recipe_params": "",
            "validate_params": "",
            "truncated": truncated,
            "error": err,
            "agent_id": agent_id,
            "past_action_summary": (
                f"recipe_capture: {op} -> {name} steps={len(steps)} "
                f"tokens={len(tokens)} gaps={len(gaps)}" + (" (truncated)" if truncated else "")
            ) if ok else f"recipe_capture failed: {err}",
        }

    if op not in _VALID_OPS:
        return done(False, f"Invalid op: {op!r}. Use capture|clear.")
    if op == "clear":
        return done(True)
    if not name:
        return done(False, "A non-empty 'name' is required for the captured recipe.")

    steps_raw, goal = _parse_report(run_json)
    if steps_raw is None:
        return done(False, "run_json must be a run_log report object/JSON string with a 'steps' list.", goal=goal)

    handoff = {}
    for key, value in _parse_obj(handoff_json).items():
        handoff[_clean_str(key, 64)] = value
    contracts = {}
    for app_id_key, shape in _parse_obj(contract_json).items():
        accepts = shape.get("accepts", []) if isinstance(shape, dict) else []
        if not isinstance(accepts, list):
            accepts = []
        contracts[_clean_str(app_id_key, 64)] = [_clean_str(a, 64) for a in accepts][:16]

    if only_ok:
        steps_raw = [s for s in steps_raw if isinstance(s, dict) and _is_ok(s.get("status"))]
    steps_raw = [s for s in steps_raw if isinstance(s, dict)]
    if not steps_raw:
        return done(False, "No usable run steps (check 'only_ok' and the report).", goal=goal)
    if len(steps_raw) > max_steps:
        steps_raw = steps_raw[:max_steps]
        truncated = True

    produced = {}  # literal handoff value -> (earlier_label, field)
    out_steps = []
    tokens = []
    gaps = []
    seen_tokens = set()

    for index, step in enumerate(steps_raw):
        if time.monotonic() > deadline:
            truncated = True
            break
        label = _clean_str(step.get("step") or step.get("label") or f"step{index + 1}", 80) or f"step{index + 1}"
        app_id = _clean_str(step.get("app_id") or step.get("step"), 64)
        tab_label = _clean_str(step.get("tab_ref") or step.get("step"), 80)
        summary = _clean_str(step.get("summary"), max_chars * 4)

        # 1) Recover params deterministically from this step's summary.
        params = {}
        for key, value in _extract_kv(summary, max_chars):
            params[key] = {"value": value, "source": "summary"}

        # 2) Fill from handoff values whose name matches an accepts key for this app.
        for accept in contracts.get(app_id, []):
            if accept not in params and accept in handoff:
                params[accept] = {"value": _clean_str(handoff[accept], max_chars), "source": "handoff:" + accept}

        # 3) Tokenize recovered values that match a handoff value produced earlier.
        emitted_params = {}
        for key, info in params.items():
            literal = info["value"]
            token = ""
            if param_mode in ("tokenize", "both") and literal in produced:
                earlier_label, field = produced[literal]
                token = "{{" + earlier_label + "." + field + "}}"
                row = {"token": token, "from_step": earlier_label, "field": field}
                if token not in seen_tokens:
                    tokens.append(row)
                    seen_tokens.add(token)
            if token:
                emitted_params[key] = token
                if param_mode == "both":
                    emitted_params[key + "_literal"] = literal
            else:
                emitted_params[key] = literal

        if not emitted_params:
            gaps.append({
                "step": label,
                "app_id": app_id,
                "reason": "no recoverable params from summary or handoff/contract",
                "hint": "handoff_card.capture {name, value} for an earlier step, or add a contract_ledger accepts key",
            })

        out_steps.append({
            "app_id": app_id,
            "tab_label": tab_label or label,
            "params": emitted_params,
            "source": summary,
        })

        # 4) Register handoff values observed in this step as produced *after*
        #    building its params, so only earlier steps become token sources.
        scan_text = summary + " " + tab_label + " " + app_id
        for field, value in handoff.items():
            literal = _clean_str(value, max_chars)
            if literal and literal in scan_text and literal not in produced:
                produced[literal] = (label, field)

    if not out_steps:
        return done(False, "No usable steps could be built from the report.", goal=goal)

    if len(tokens) > max_steps:
        tokens = tokens[:max_steps]
        truncated = True
    if len(gaps) > max_steps:
        gaps = gaps[:max_steps]
        truncated = True

    recipe_params = {"op": "save", "name": name, "title": title, "steps": out_steps}
    known_apps = []
    for step in out_steps:
        if step["app_id"] and step["app_id"] not in known_apps:
            known_apps.append(step["app_id"])
    validate_params = {"steps": out_steps, "known_apps": known_apps}

    result = done(True, goal=goal, steps=out_steps, tokens=tokens, gaps=gaps)
    result["recipe_json"] = _json_line(out_steps, max_chars * 10)
    result["recipe_params"] = _json_line(recipe_params, max_chars * 12)
    result["validate_params"] = _json_line(validate_params, max_chars * 12)
    return result


def generate_recipe_capture_interface(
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
        request_lines.append(f"  Op: {_clean_str(params.get('op'), 32)}")

    def success_lines(res: dict):
        lines = [
            f"  Recipe: {res.get('name', '')}"
            + (f" - {res.get('title')}" if res.get("title") else ""),
            f"  Steps: {res.get('step_count', 0)}  Tokens: {res.get('token_count', 0)}  "
            f"Gaps: {len(res.get('gaps', []))}",
        ]
        for step in res.get("steps", [])[:16]:
            if not isinstance(step, dict):
                continue
            params_map = step.get("params", {}) or {}
            refs = ", ".join(f"{k}={v}" for k, v in list(params_map.items())[:4])
            lines.append(f"  {step.get('app_id', '?')} ({step.get('tab_label', '')}) <- {refs}")
        for gap in res.get("gaps", [])[:8]:
            lines.append(f"  Gap: {gap.get('step', '?')} ({gap.get('app_id', '')}) - {gap.get('reason', '')}")
        if res.get("recipe_params"):
            lines.append(f"  Next (recipe_book.save): {res['recipe_params']}")
        if res.get("validate_params"):
            lines.append(f"  Next (plan_validate): {res['validate_params']}")
        if res.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "recipe_capture",
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Run execute with {"op":"capture","run_json":<run_log report>,"name":"..."}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class RecipeCaptureHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_recipe_capture_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        if not config and agent_id and ctx is not None:
            try:
                config = ctx.get_app_config(agent_id, "recipe_capture") or {}
            except Exception:
                config = {}

        result = execute_recipe_capture(
            run_json=params.get("run_json"),
            handoff_json=params.get("handoff_json"),
            contract_json=params.get("contract_json"),
            op=params.get("op", "capture") or "capture",
            name=params.get("name", "captured"),
            title=params.get("title", "") or "",
            param_mode=params.get("param_mode", "tokenize") or "tokenize",
            only_ok=params.get("only_ok", True),
            max_steps=params.get("max_steps", config.get("max_steps", _DEFAULT_MAX_STEPS)),
            max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=agent_id,
        )
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [{
                "app_id": "recipe_capture",
                "tab_label": tab_label,
                "params": {"result": stored, "agent_id": agent_id},
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "recipe_capture ran"
        return f"recipe_capture failed: {result.get('error', 'unknown error')}"
