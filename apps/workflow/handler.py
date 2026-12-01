from __future__ import annotations

import json
import re
import time
from typing import Optional

from apps._lib.interface import app_header, build_interface, tab_result
from apps._lib.output import truncate_text, truncate_lines, mark_truncated, finalize_interface
from core.app.app_manager import AppHandler

_DEFAULT_MAX_STEPS = 8
_HARD_MAX_STEPS = 8
_DEFAULT_MAX_CHARS = 6000
_HARD_MAX_CHARS = 12000
_DEFAULT_TIMEOUT = 10
_HARD_TIMEOUT = 60
_STEP_STR_CHARS = 200
_INTERFACE_LINES = 48

# Issue #344: explicit bounded executor. ``mode="stage"`` (default) keeps the
# original fan-out behaviour; ``mode="run"`` executes the declared step list in
# order through the already-registered handlers and binds earlier results into
# later params with ``{{label.field}}`` / ``{{step_index.field}}`` tokens.
_DEFAULT_MODE = "stage"
_MODES = ("stage", "run")
_RESULT_SUMMARY_CHARS = 500
_MAX_BOUND_CHARS = 4000
_MAX_PARAM_CHARS = 4000
_MAX_STEPS_JSON_CHARS = 60000
_MAX_HINT_ACTION_CHARS = 900
_MAX_HINTS = 3
_MAX_ERROR_CHARS = 300
_LABEL_RE = re.compile(r"^[A-Za-z0-9_\-]{1,32}$")
_TOKEN_RE = re.compile(r"\{\{\s*([A-Za-z0-9_][A-Za-z0-9_.\-]{0,127})\s*\}\}")
_TOKEN_START_RE = re.compile(r"\{\{")


class _TokenError(ValueError):
    """A ``{{...}}`` binding token that cannot be resolved before execution."""

# Issue #212: no static per-app allowlist. Any well-formed app id may be a
# stage — core's process_tab_operations is the single choke point that enforces
# install/enable policy (it catches ValueError and skips unauthorized tabs).
# Injected workflow config may optionally narrow the set via ``allowed_apps``
# or ``denied_apps``; rejected stages are surfaced explicitly instead of being
# silently dropped.
_APP_ID_RE = re.compile(r"^[A-Za-z0-9_]{1,64}$")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _clean_str(value, max_chars: int = _STEP_STR_CHARS) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = _CONTROL_RE.sub(" ", text)
    text, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text.strip()


def _config_app_list(cfg: dict, key: str) -> set[str]:
    """Read an optional list/set of app ids from the injected workflow config."""
    raw = cfg.get(key)
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            raw = [raw]
    if not isinstance(raw, (list, tuple, set)):
        return set()
    return {str(x).strip() for x in raw if str(x).strip()}


def _builtin_steps(params: dict, app_config: dict) -> list[dict]:
    cfg = app_config if isinstance(app_config, dict) else {}
    default_path = _clean_str(cfg.get("default_path", ""))

    query = _clean_str(params.get("query", ""))
    search_path = _clean_str(params.get("searchPath", "")) or default_path
    file_path = _clean_str(params.get("filePath", "")) or default_path
    old_string = _clean_str(params.get("oldString", ""))
    new_string = _clean_str(params.get("newString", ""))
    test_command = _clean_str(params.get("testCommand", ""))

    return [
        {
            "app_id": "file_search",
            "tab_label": "1 · Search",
            "params": {"query": query, "path": search_path, "max_results": 20, "case_sensitive": False},
        },
        {
            "app_id": "read_from_file",
            "tab_label": "2 · Read",
            "params": {"filePath": file_path},
        },
        {
            "app_id": "edit_file",
            "tab_label": "3 · Edit",
            "params": {"filePath": file_path, "oldString": old_string, "newString": new_string, "replaceAll": False},
        },
        {
            "app_id": "terminal",
            "tab_label": "4 · Test",
            "params": {"command": test_command, "timeout": 5000},
        },
    ]


def _custom_steps(params: dict, app_config: Optional[dict] = None) -> tuple[list[dict], list[dict]]:
    raw = params.get("stepsJson", "")
    if not raw or not str(raw).strip():
        return [], []
    try:
        parsed = json.loads(str(raw))
    except (ValueError, TypeError):
        return [], []
    if not isinstance(parsed, list):
        return [], []

    cfg = app_config if isinstance(app_config, dict) else {}
    allowed = _config_app_list(cfg, "allowed_apps")
    denied = _config_app_list(cfg, "denied_apps")

    steps: list[dict] = []
    rejected: list[dict] = []
    for index, item in enumerate(parsed, start=1):
        if not isinstance(item, dict):
            rejected.append({"index": index, "app_id": "", "reason": "step is not an object"})
            continue
        app_id = _clean_str(item.get("app_id", ""), 64)
        if not _APP_ID_RE.match(app_id):
            rejected.append({"index": index, "app_id": app_id, "reason": "invalid app_id"})
            continue
        if allowed and app_id not in allowed:
            rejected.append({
                "index": index, "app_id": app_id,
                "reason": "not in workflow allowed_apps config",
            })
            continue
        if app_id in denied:
            rejected.append({
                "index": index, "app_id": app_id,
                "reason": "in workflow denied_apps config",
            })
            continue
        label = _clean_str(item.get("tab_label", ""), 64)
        raw_params = item.get("params", {})
        clean_params = {}
        if isinstance(raw_params, dict):
            for k, v in raw_params.items():
                key = _clean_str(k, 64)
                if key:
                    clean_params[key] = _clean_str(v)
        steps.append({"app_id": app_id, "tab_label": label or None, "params": clean_params})
    return steps, rejected


# ---------------------------------------------------------------------------
# Issue #344: mode="run" — bounded sequential executor
# ---------------------------------------------------------------------------

def _mode_value(value) -> str:
    mode = str(value or _DEFAULT_MODE).strip().lower()
    return mode if mode in _MODES else _DEFAULT_MODE


def _bool_value(value, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    if value is None or value == "":
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off"):
        return False
    return default


def _run_param_value(value, key: str):
    """Keep a step param JSON-typed (so ``{{...}}`` can bind numbers/lists)."""
    if isinstance(value, str):
        text = value.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
        if len(text) > _MAX_PARAM_CHARS:
            text, _, _ = truncate_text(text, max_chars=_MAX_PARAM_CHARS, marker="...")
        return text
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, (dict, list)):
        try:
            raw = json.dumps(value, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            raise ValueError(f"params[{key!r}] is not JSON-serializable")
        if len(raw) > _MAX_PARAM_CHARS:
            raise ValueError(
                f"params[{key!r}] is {len(raw)} chars (hard cap {_MAX_PARAM_CHARS})"
            )
        return value
    raise ValueError(f"params[{key!r}] must be a JSON value")


def _parse_run_steps(steps_json, app_config: Optional[dict]) -> tuple[list[dict], list[dict]]:
    """Parse the run-mode step list: {app_id, params, label?} objects, in order."""
    raw = steps_json if isinstance(steps_json, str) else ""
    if not raw.strip():
        return [], [{"index": 0, "app_id": "", "reason": "mode=run requires a non-empty stepsJson list"}]
    if len(raw) > _MAX_STEPS_JSON_CHARS:
        return [], [{
            "index": 0, "app_id": "",
            "reason": f"stepsJson is {len(raw)} chars (hard cap {_MAX_STEPS_JSON_CHARS})",
        }]
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return [], [{"index": 0, "app_id": "", "reason": "stepsJson is not valid JSON"}]
    if not isinstance(parsed, list):
        return [], [{"index": 0, "app_id": "", "reason": "stepsJson must be a JSON list"}]

    cfg = app_config if isinstance(app_config, dict) else {}
    allowed = _config_app_list(cfg, "allowed_apps")
    denied = _config_app_list(cfg, "denied_apps")

    steps: list[dict] = []
    rejected: list[dict] = []
    seen_labels: dict[str, int] = {}
    for index, item in enumerate(parsed, start=1):
        if not isinstance(item, dict):
            rejected.append({"index": index, "app_id": "", "reason": "step is not an object"})
            continue
        app_id = _clean_str(item.get("app_id", ""), 64)
        if not _APP_ID_RE.match(app_id):
            rejected.append({"index": index, "app_id": app_id, "reason": "invalid app_id"})
            continue
        if app_id == "workflow":
            rejected.append({
                "index": index, "app_id": app_id,
                "reason": "workflow cannot invoke itself in run mode (no recursion in v1)",
            })
            continue
        if allowed and app_id not in allowed:
            rejected.append({
                "index": index, "app_id": app_id,
                "reason": "not in workflow allowed_apps config",
            })
            continue
        if app_id in denied:
            rejected.append({
                "index": index, "app_id": app_id,
                "reason": "in workflow denied_apps config",
            })
            continue

        label = _clean_str(item.get("label", item.get("tab_label", "")), 32)
        if label and (not _LABEL_RE.match(label) or label.isdigit()):
            rejected.append({
                "index": index, "app_id": app_id,
                "reason": "label must be 1-32 chars of [A-Za-z0-9_-] and not all digits",
            })
            continue
        label = label or f"step_{index}"
        if label in seen_labels:
            rejected.append({
                "index": index, "app_id": app_id,
                "reason": f"duplicate label {label!r} (also step {seen_labels[label]})",
            })
            continue

        raw_params = item.get("params", {})
        if not isinstance(raw_params, dict):
            rejected.append({
                "index": index, "app_id": app_id, "reason": "params must be an object",
            })
            continue
        clean_params: dict = {}
        problem = ""
        for key, value in raw_params.items():
            clean_key = _clean_str(key, 64)
            if not clean_key:
                problem = "empty params key"
                break
            try:
                clean_params[clean_key] = _run_param_value(value, clean_key)
            except ValueError as exc:
                problem = str(exc)
                break
        if problem:
            rejected.append({"index": index, "app_id": app_id, "reason": problem})
            continue

        seen_labels[label] = index
        steps.append({"index": index, "label": label, "app_id": app_id, "params": clean_params})
    return steps, rejected


def _token_syntax_error(value) -> str:
    """Return a message when a string contains malformed ``{{`` token syntax."""
    if isinstance(value, str):
        for match in _TOKEN_START_RE.finditer(value):
            if not _TOKEN_RE.match(value, match.start()):
                snippet = _clean_str(value[match.start():match.start() + 40], 40)
                return (
                    f"malformed token near {snippet!r} "
                    "(expected {{label.field}} or {{step_index.field}})"
                )
    elif isinstance(value, dict):
        for item in value.values():
            problem = _token_syntax_error(item)
            if problem:
                return problem
    elif isinstance(value, list):
        for item in value:
            problem = _token_syntax_error(item)
            if problem:
                return problem
    return ""


def _iter_token_refs(value):
    if isinstance(value, str):
        for match in _TOKEN_RE.finditer(value):
            yield match.group(1)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _iter_token_refs(item)
    elif isinstance(value, list):
        for item in value:
            yield from _iter_token_refs(item)


def _resolve_token(ref: str, results: dict):
    name, sep, field = ref.partition(".")
    if not sep or not field.strip():
        raise _TokenError(f"token '{{{{{ref}}}}}' must be '{{{{name.field}}}}'")
    if name not in results:
        known = ", ".join(sorted(results, key=lambda s: (not s.isdigit(), len(s), s))[:12]) or "(none)"
        raise _TokenError(
            f"token '{{{{{ref}}}}}' refers to unknown step {name!r}; known earlier steps: {known}"
        )
    current = results[name]
    for part in field.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, (list, tuple)) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            if isinstance(current, dict):
                available = ", ".join(sorted(str(k) for k in current)[:10]) or "(none)"
            else:
                available = type(current).__name__
            raise _TokenError(
                f"token '{{{{{ref}}}}}' has no field {part!r}; available: {available}"
            )
    return current


def _bound_token_value(ref: str, results: dict) -> tuple[object, bool]:
    value = _resolve_token(ref, results)
    if isinstance(value, str):
        text, was_truncated, _ = truncate_text(
            value, max_chars=_MAX_BOUND_CHARS, marker="... [truncated]"
        )
        return text, was_truncated
    try:
        raw = json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        raw = str(value)
    if len(raw) > _MAX_BOUND_CHARS:
        raise _TokenError(
            f"token '{{{{{ref}}}}}' resolves to a non-scalar larger than "
            f"{_MAX_BOUND_CHARS} chars"
        )
    return value, False


def _token_text(value) -> str:
    if isinstance(value, str):
        return value
    if value is None:
        return ""
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(value)


def _bind_value(value, results: dict, state: dict):
    """Substitute tokens in one JSON value, capping every bound string."""
    if isinstance(value, str):
        problem = _token_syntax_error(value)
        if problem:
            raise _TokenError(problem)
        whole = _TOKEN_RE.fullmatch(value)
        if whole is not None:
            bound, was_truncated = _bound_token_value(whole.group(1), results)
            state["used"].append(whole.group(1))
            state["truncated"] = state["truncated"] or was_truncated
            return bound

        def _replace(match):
            ref = match.group(1)
            state["used"].append(ref)
            bound, was_truncated = _bound_token_value(ref, results)
            state["truncated"] = state["truncated"] or was_truncated
            text = _token_text(bound)
            if len(text) > _MAX_BOUND_CHARS:
                text, _, _ = truncate_text(
                    text, max_chars=_MAX_BOUND_CHARS, marker="... [truncated]"
                )
                state["truncated"] = True
            return text

        return _TOKEN_RE.sub(_replace, value)
    if isinstance(value, dict):
        return {key: _bind_value(item, results, state) for key, item in value.items()}
    if isinstance(value, list):
        return [_bind_value(item, results, state) for item in value]
    return value


def _bind_params(params: dict, results: dict) -> tuple[dict, list[str], bool]:
    state = {"used": [], "truncated": False}
    bound = _bind_value(params, results, state)
    return bound, state["used"], state["truncated"]


def _summarize_result(result, max_chars: int) -> tuple[str, bool]:
    """One bounded, human-observable line per step result."""
    if not isinstance(result, dict):
        text, was_truncated, _ = truncate_text(
            _token_text(result), max_chars=max_chars, marker="..."
        )
        return text, was_truncated
    parts: list[str] = []
    if result.get("success") is False:
        parts.append("error: " + str(result.get("error") or "unknown error"))
    else:
        summary = result.get("past_action_summary")
        if summary:
            parts.append(str(summary))
        extras = []
        for key in ("path", "file_path", "entry_count", "match_count", "returned_count",
                    "line_count", "exit_code", "bytes_written", "size"):
            if key in result and result[key] not in (None, ""):
                extras.append(f"{key}={_clean_str(result[key], 60)}")
        if extras:
            parts.append(", ".join(extras[:6]))
        if not parts:
            parts.append("ok")
    text, was_truncated, _ = truncate_text(
        " | ".join(parts), max_chars=max_chars, marker="..."
    )
    return text, was_truncated


def _bounded_action(params: dict, max_chars: int = _MAX_HINT_ACTION_CHARS) -> dict:
    """A paste-ready action whose strings/rows are bounded for tab storage."""
    clipped: dict = {}
    for key, value in params.items():
        if str(key).startswith("_"):
            continue
        clean_key = _clean_str(key, 64)
        if not clean_key:
            continue
        if isinstance(value, str):
            clipped[clean_key] = _clean_str(value, 200)
        elif value is None or isinstance(value, (bool, int, float)):
            clipped[clean_key] = value
        else:
            clipped[clean_key] = _clean_str(
                json.dumps(value, ensure_ascii=False, default=str), 200
            )
    try:
        raw = json.dumps(clipped, ensure_ascii=False)
    except (TypeError, ValueError):
        raw = str(clipped)
    if len(raw) > max_chars:
        clipped_json, _, _ = truncate_text(raw, max_chars=max_chars, marker="...")
        return {"_truncated": True, "params_json": clipped_json}
    return clipped


def _plan_text(selected: list[dict], rejected: list[dict], preview_chars: int) -> str:
    plan_rows = []
    for idx, step in enumerate(selected, start=1):
        label = step.get("label") or step.get("tab_label") or f"{idx} · {step['app_id']}"
        plan_rows.append(f"{idx}. {step['app_id']}  ({label})")
        for key, value in step.get("params", {}).items():
            preview = _clean_str(value, preview_chars)
            if preview:
                plan_rows.append(f"     {key}: {preview}")
    for rej in rejected:
        plan_rows.append(
            f"{rej['index']}. {rej.get('app_id') or '(invalid app_id)'}  "
            f"(rejected: {rej.get('reason', 'policy')})"
        )
    return "\n".join(plan_rows)


def _step_failure_text(index: int, label: str, error: str) -> str:
    text = f"step {index} ({label}) failed: {error}"
    text, _, _ = truncate_text(text, max_chars=_MAX_ERROR_CHARS, marker="...")
    return text


def _run_result_failure(error: str, **extra) -> dict:
    error, _, _ = truncate_text(error, max_chars=_MAX_ERROR_CHARS, marker="...")
    result = {
        "success": False,
        "mode": "run",
        "recipe": "custom",
        "steps": [],
        "step_count": 0,
        "executed_count": 0,
        "first_failure": None,
        "next_step_hints": [],
        "truncated": False,
        "error": error,
        "past_action_summary": f"Workflow run failed: {error}",
    }
    result.update(extra)
    return result


def _preflight_step(
    step: dict,
    agent_id: Optional[str],
    app_tab_mgr,
    agent_app_mgr,
) -> str:
    """Validate one run step against the existing registry/install policy."""
    app_id = step["app_id"]
    if app_tab_mgr is None:
        return "mode=run requires the app tab manager (unavailable in this context)"
    registry = getattr(app_tab_mgr, "_app_registry", None)
    if registry is None or registry.get_app(app_id) is None:
        return f"unknown app '{app_id}'"
    if agent_app_mgr is not None:
        record = agent_app_mgr.get_agent_app(agent_id or "", app_id)
        if record is None:
            return f"app '{app_id}' is not installed for this agent"
        if not record.is_enabled:
            return f"app '{app_id}' is disabled for this agent"
    handlers = getattr(app_tab_mgr, "_handlers", {})
    handler = handlers.get(app_id) if isinstance(handlers, dict) else None
    if handler is None:
        return f"no handler registered for app '{app_id}'"
    if not callable(getattr(handler, "execute", None)):
        return f"handler for app '{app_id}' has no execute()"
    return ""


def _execute_run(
    recipe: str,
    steps_json,
    max_steps: int,
    max_chars: int,
    timeout_seconds: int,
    stop_on_error: bool,
    agent_id: Optional[str],
    app_config: Optional[dict],
    app_tab_mgr,
    agent_app_mgr,
) -> dict:
    if recipe != "custom":
        return _run_result_failure(
            "mode=run requires recipe=custom with an explicit stepsJson step list "
            "(the built-in recipe stays a human-staged rehearsal)"
        )

    steps, rejected = _parse_run_steps(steps_json, app_config)
    if rejected:
        reason = rejected[0].get("reason", "invalid step")
        first = rejected[0].get("index", 0)
        shown_rejected = rejected[:max_steps]
        return _run_result_failure(
            f"{len(rejected)} step(s) rejected; first: step {first}: {reason}",
            rejected=shown_rejected,
            plan=_plan_text([], shown_rejected, 80),
        )
    if not steps:
        return _run_result_failure(
            "mode=run requires a non-empty stepsJson list"
        )

    dropped = 0
    if len(steps) > max_steps:
        dropped = len(steps) - max_steps
        steps = steps[:max_steps]

    plan, plan_was_truncated, _ = truncate_text(
        _plan_text(steps, [], 80), max_chars=max_chars
    )
    truncated = plan_was_truncated or dropped > 0

    labels = {step["label"]: step["index"] for step in steps}
    preflight_errors: dict[int, str] = {}
    for step in steps:
        error = _preflight_step(step, agent_id, app_tab_mgr, agent_app_mgr)
        if error:
            preflight_errors[step["index"]] = error
            continue
        syntax = _token_syntax_error(step["params"])
        if syntax:
            preflight_errors[step["index"]] = syntax
            continue
        for ref in _iter_token_refs(step["params"]):
            name, sep, field = ref.partition(".")
            if not sep or not field.strip():
                preflight_errors[step["index"]] = (
                    f"token '{{{{{ref}}}}}' must be '{{{{name.field}}}}'"
                )
                break
            if name in labels:
                target = labels[name]
            elif name.isdigit() and 1 <= int(name) <= len(steps):
                target = int(name)
            else:
                preflight_errors[step["index"]] = (
                    f"token '{{{{{ref}}}}}' refers to unknown step {name!r}"
                )
                break
            if target >= step["index"]:
                preflight_errors[step["index"]] = (
                    f"token '{{{{{ref}}}}}' can only bind an earlier step "
                    f"(step {target} is not before step {step['index']})"
                )
                break

    if preflight_errors:
        first_index = min(preflight_errors)
        step_rows = []
        for step in steps:
            error = preflight_errors.get(step["index"])
            status = "error" if error else "skipped"
            step_rows.append({
                "index": step["index"],
                "label": step["label"],
                "app_id": step["app_id"],
                "status": status,
                "result_summary": error or "skipped: pipeline failed preflight",
                "duration_ms": 0,
            })
        first = next(s for s in step_rows if s["index"] == first_index)
        error_text = _step_failure_text(
            first_index, first["label"], preflight_errors[first_index]
        )

        first_params = next(s["params"] for s in steps if s["index"] == first_index)
        has_tokens = bool(list(_iter_token_refs(first_params)))
        hint = {
            "kind": "fix",
            "index": first_index,
            "label": first["label"],
            "command": "execute",
            "app_id": first["app_id"],
            "action": {} if has_tokens else _bounded_action(first_params),
        }
        if has_tokens:
            hint["has_tokens"] = True
            hint["note"] = "fix the unresolved/bound parameter before retrying this step"
        hints = [hint]
        return {
            "success": False,
            "mode": "run",
            "recipe": "custom",
            "steps": step_rows,
            "step_count": len(steps),
            "executed_count": 0,
            "first_failure": {
                "index": first_index,
                "label": first["label"],
                "app_id": first["app_id"],
                "error": preflight_errors[first_index],
            },
            "next_step_hints": hints[:_MAX_HINTS],
            "plan": plan,
            "truncated": truncated,
            "error": error_text,
            "past_action_summary": _clean_str(
                f"Workflow run blocked at step {first_index} ({first['label']}): "
                f"{preflight_errors[first_index]}",
                200,
            ),
        }

    summary_budget = max(80, min(_RESULT_SUMMARY_CHARS, max_chars // max(1, len(steps))))
    results_by_ref: dict[str, dict] = {}
    step_rows: list[dict] = []
    bound_by_index: dict[int, dict] = {}
    first_failure: Optional[dict] = None
    first_failure_error = ""
    stop_reason = ""
    deadline = time.monotonic() + timeout_seconds

    for step in steps:
        index = step["index"]
        label = step["label"]
        if first_failure is not None and stop_on_error:
            step_rows.append({
                "index": index, "label": label, "app_id": step["app_id"],
                "status": "skipped",
                "result_summary": "skipped: stop_on_error after an earlier failure",
                "duration_ms": 0,
            })
            continue
        if stop_reason:
            step_rows.append({
                "index": index, "label": label, "app_id": step["app_id"],
                "status": "skipped", "result_summary": stop_reason, "duration_ms": 0,
            })
            continue
        if time.monotonic() > deadline:
            stop_reason = f"skipped: run time budget ({timeout_seconds}s) exhausted"
            truncated = True
            step_rows.append({
                "index": index, "label": label, "app_id": step["app_id"],
                "status": "skipped", "result_summary": stop_reason, "duration_ms": 0,
            })
            if first_failure is None:
                first_failure = {
                    "index": index, "label": label, "app_id": step["app_id"],
                    "error": stop_reason,
                }
                first_failure_error = _step_failure_text(index, label, stop_reason)
            continue

        started = time.monotonic()
        try:
            bound_params, used_tokens, bind_truncated = _bind_params(
                step["params"], results_by_ref
            )
            bound_by_index[index] = bound_params
        except _TokenError as exc:
            duration_ms = int((time.monotonic() - started) * 1000)
            error = _clean_str(exc, _MAX_ERROR_CHARS)
            step_rows.append({
                "index": index, "label": label, "app_id": step["app_id"],
                "status": "error", "result_summary": f"binding error: {error}",
                "duration_ms": duration_ms,
            })
            if first_failure is None:
                first_failure = {
                    "index": index, "label": label, "app_id": step["app_id"],
                    "error": error,
                }
                first_failure_error = _step_failure_text(index, label, error)
            continue

        result = None
        handler_error = ""
        handlers = getattr(app_tab_mgr, "_handlers", None)
        handler = handlers.get(step["app_id"]) if isinstance(handlers, dict) else None
        action = dict(bound_params)
        action["agent_id"] = agent_id or ""
        if agent_app_mgr is not None:
            record = agent_app_mgr.get_agent_app(agent_id or "", step["app_id"])
            if record is not None and record.config:
                try:
                    action["_app_config"] = json.loads(record.config)
                except (json.JSONDecodeError, TypeError):
                    pass
        try:
            if handler is None:
                raise RuntimeError(f"no handler registered for app '{step['app_id']}'")
            result = handler.execute(action)
        except Exception as exc:  # isolate a faulty step, mirror the runner
            handler_error = f"handler exception: {type(exc).__name__}: {exc}"
            result = {"success": False, "error": handler_error}
        duration_ms = int((time.monotonic() - started) * 1000)

        if not isinstance(result, dict):
            handler_error = "handler returned a non-object result"
            result = {"success": False, "error": handler_error}
        summary, summary_truncated = _summarize_result(result, summary_budget)
        truncated = truncated or summary_truncated or bind_truncated
        if result.get("success") is False or handler_error:
            error = _clean_str(
                result.get("error") or handler_error or "unknown error",
                _MAX_ERROR_CHARS,
            )
            step_rows.append({
                "index": index, "label": label, "app_id": step["app_id"],
                "status": "error", "result_summary": summary,
                "duration_ms": duration_ms,
            })
            if first_failure is None:
                first_failure = {
                    "index": index, "label": label, "app_id": step["app_id"],
                    "error": error,
                }
                first_failure_error = _step_failure_text(index, label, error)
            continue

        # Only successful results are referenceable. Deep-copy through JSON so a
        # later binding cannot mutate an earlier step's outcome.
        try:
            results_by_ref[label] = json.loads(
                json.dumps(result, ensure_ascii=False, default=str)
            )
        except (TypeError, ValueError):
            results_by_ref[label] = {"success": True, "past_action_summary": summary}
        results_by_ref[str(index)] = results_by_ref[label]
        step_rows.append({
            "index": index, "label": label, "app_id": step["app_id"],
            "status": "ok", "result_summary": summary,
            "duration_ms": duration_ms,
        })

    success = first_failure is None and not truncated
    hints = []
    if first_failure is not None:
        failed_index = first_failure["index"]
        raw_failed_params = next(
            s["params"] for s in steps if s["index"] == failed_index
        )
        if failed_index in bound_by_index:
            hints.append({
                "kind": "retry",
                "index": failed_index,
                "label": first_failure["label"],
                "command": "execute",
                "app_id": first_failure["app_id"],
                "action": _bounded_action(bound_by_index[failed_index]),
            })
        else:
            # The step never got a resolved action (binding/preflight failure),
            # so a paste-ready retry would only replay the broken token.
            hints.append({
                "kind": "fix",
                "index": failed_index,
                "label": first_failure["label"],
                "command": "execute",
                "app_id": first_failure["app_id"],
                "action": {},
                "has_tokens": bool(list(_iter_token_refs(raw_failed_params))),
                "note": "fix the unresolved/bound parameter before retrying this step",
            })
        for row in step_rows:
            if len(hints) >= _MAX_HINTS:
                break
            if row["status"] != "skipped" or row["index"] <= failed_index:
                continue
            original = next(s for s in steps if s["index"] == row["index"])
            action = _bounded_action(original["params"])
            hints.append({
                "kind": "next",
                "index": row["index"],
                "label": row["label"],
                "command": "execute",
                "app_id": row["app_id"],
                "action": action,
                "has_tokens": bool(list(_iter_token_refs(original["params"]))),
            })

    if first_failure is not None:
        error = first_failure_error
    elif truncated and dropped:
        error = (
            f"pipeline truncated to max_steps={max_steps} "
            f"({dropped} step(s) not run)"
        )
    elif truncated:
        error = "pipeline output was truncated by the size budget"
    else:
        error = ""

    executed = [row for row in step_rows if row["status"] in ("ok", "error")]
    ok_count = len([row for row in step_rows if row["status"] == "ok"])
    chain = " -> ".join(step["app_id"] for step in steps[: max_steps])
    if first_failure is not None:
        summary_text = (
            f"Workflow run stopped at step {first_failure['index']} "
            f"({first_failure['label']}): {first_failure['error']}"
        )
    else:
        summary_text = f"Workflow run {ok_count}/{len(step_rows)} step(s) ok: {chain}"

    return {
        "success": success,
        "mode": "run",
        "recipe": recipe,
        "steps": step_rows,
        "step_count": len(steps),
        "executed_count": len(executed),
        "first_failure": first_failure,
        "next_step_hints": hints[:_MAX_HINTS],
        "plan": plan,
        "truncated": truncated,
        "dropped_steps": dropped,
        "error": error,
        "past_action_summary": _clean_str(summary_text, 200),
    }


def execute_workflow(
    recipe: str = "search_read_edit_test",
    query: str = "",
    search_path: str = "",
    file_path: str = "",
    old_string: str = "",
    new_string: str = "",
    test_command: str = "",
    steps_json: str = "",
    max_steps: int = _DEFAULT_MAX_STEPS,
    max_chars: int = _DEFAULT_MAX_CHARS,
    timeout_seconds: int = _DEFAULT_TIMEOUT,
    agent_id: Optional[str] = None,
    app_config: Optional[dict] = None,
    mode: str = _DEFAULT_MODE,
    stop_on_error: bool = True,
    app_tab_mgr=None,
    agent_app_mgr=None,
) -> dict:
    max_steps = _clamp_int(max_steps, _DEFAULT_MAX_STEPS, 1, _HARD_MAX_STEPS)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    raw_mode = str(mode or _DEFAULT_MODE).strip().lower()
    if raw_mode not in _MODES:
        return {
            "success": False,
            "error": "mode must be 'stage' (default fan-out) or 'run' (bounded executor)",
        }
    if raw_mode == "run":
        return _execute_run(
            recipe=recipe if recipe in ("search_read_edit_test", "custom") else "search_read_edit_test",
            steps_json=steps_json,
            max_steps=max_steps,
            max_chars=max_chars,
            timeout_seconds=timeout_seconds,
            stop_on_error=_bool_value(stop_on_error, True),
            agent_id=agent_id,
            app_config=app_config,
            app_tab_mgr=app_tab_mgr,
            agent_app_mgr=agent_app_mgr,
        )
    recipe = recipe if recipe in ("search_read_edit_test", "custom") else "search_read_edit_test"

    forwarded = {
        "query": query,
        "searchPath": search_path,
        "filePath": file_path,
        "oldString": old_string,
        "newString": new_string,
        "testCommand": test_command,
    }
    rejected: list[dict] = []
    if recipe == "custom":
        steps, rejected = _custom_steps({"stepsJson": steps_json}, app_config)
        if not steps and not rejected:
            return {
                "success": False,
                "error": "recipe=custom requires a valid non-empty stepsJson list of apps",
                "recipe": recipe,
            }
    else:
        steps = _builtin_steps(forwarded, app_config if isinstance(app_config, dict) else {})

    deadline = time.monotonic() + timeout_seconds
    truncated = False
    selected = []
    for step in steps:
        if len(selected) >= max_steps:
            truncated = True
            break
        if time.monotonic() > deadline:
            truncated = True
            break
        selected.append(step)

    open_tabs = []
    plan_rows = []
    for idx, step in enumerate(selected, start=1):
        step_params = dict(step.get("params", {}))
        step_params["agent_id"] = agent_id or ""
        label = step.get("tab_label") or f"{idx} · {step['app_id']}"
        open_tabs.append({"app_id": step["app_id"], "tab_label": label, "params": step_params})
        plan_rows.append(f"{idx}. {step['app_id']}  ({label})")
        for k, v in step_params.items():
            if k == "agent_id":
                continue
            preview = _clean_str(v, 80)
            if preview:
                plan_rows.append(f"     {k}: {preview}")

    for rej in rejected:
        plan_rows.append(
            f"{rej['index']}. {rej.get('app_id') or '(invalid app_id)'}  "
            f"(rejected: {rej.get('reason', 'policy')})"
        )

    plan = "\n".join(plan_rows)
    plan, t_clip, _ = truncate_text(plan, max_chars=max_chars)
    truncated = truncated or t_clip

    step_summaries = [
        {"index": i, "app_id": s["app_id"], "tab_label": s.get("tab_label") or f"{i} · {s['app_id']}"}
        for i, s in enumerate(selected, start=1)
    ]
    chain = " -> ".join(s["app_id"] for s in selected)
    return {
        "success": True,
        "recipe": recipe,
        "steps": step_summaries,
        "step_count": len(selected),
        "opened_tabs": len(open_tabs),
        "rejected": rejected,
        "plan": plan,
        "truncated": truncated,
        "_open_tabs": open_tabs,
        "past_action_summary": mark_truncated(
            f"Workflow '{recipe}' fanned out {len(selected)} step(s): {chain}"
            + (f", rejected {len(rejected)}" if rejected else "")
            , truncated
        ),
    }


def generate_workflow_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = tab_result(params)

    agent = params.get("agent_id") or ""
    recipe = params.get("recipe", "search_read_edit_test")
    mode = _mode_value(params.get("mode"))
    request_lines = []
    if agent:
        request_lines.append(f"  Agent: {agent}")
    request_lines.append(f"  Recipe: {recipe}")
    if mode == "run" or (isinstance(result, dict) and result.get("mode") == "run"):
        request_lines.append("  Mode: run (bounded sequential executor)")
    if params.get("query"):
        request_lines.append(f"  Query: {_clean_str(params.get('query'), 80)}")
    if params.get("filePath"):
        request_lines.append(f"  File: {_clean_str(params.get('filePath'), 120)}")
    if recipe == "custom" and params.get("stepsJson"):
        request_lines.append(f"  stepsJson: {_clean_str(params.get('stepsJson'), 120)}")

    def success_lines(res: dict):
        # Issue #567: cap seeded rows before building lines (#446 owns the
        # duplicate-render reconciliation; the empty-plan path is unchanged).
        steps = (res.get("steps", []) or [])[:20]
        rejected = (res.get("rejected", []) or [])[:20]
        plan = res.get("plan", "")
        lines = [
            f"  Tabs opened: {res.get('opened_tabs', 0)}" + ("  (truncated)" if res.get("truncated") else ""),
        ]
        if plan:
            lines.append(f"  Stages: {len(steps)} selected, {len(rejected)} rejected (see plan)")
        else:
            lines.append("  Stages:")
            for step in steps:
                lines.append(f"    {step['index']}. {step['app_id']}  ({step.get('tab_label', '')})")
            for rej in rejected:
                lines.append(
                    f"    {rej.get('index', '?')}. {rej.get('app_id') or '(invalid app_id)'}  "
                    f"(rejected: {rej.get('reason', 'policy')})"
                )
        if plan:
            lines.append("")
            for line in plan.splitlines()[:14]:
                lines.append(f"  {line}")
        return lines

    def run_lines(res: dict):
        lines = [
            f"  Mode: run  Steps: {res.get('step_count', 0)}  "
            f"Executed: {res.get('executed_count', 0)}"
            + ("  (truncated)" if res.get("truncated") else ""),
            "  Outcomes:",
        ]
        tags = {"ok": "ok", "error": "ERR", "skipped": "skip"}
        for step in res.get("steps", []):
            tag = tags.get(step.get("status"), "?")
            lines.append(
                f"    {step.get('index', '?')}. {step.get('label', '')} "
                f"[{step.get('app_id', '')}] {tag} {step.get('duration_ms', 0)}ms"
            )
            summary = step.get("result_summary") or ""
            if summary:
                lines.append(f"       {summary}")
        failure = res.get("first_failure")
        if failure:
            lines.append(
                f"  First failure: {failure.get('index', '?')}. "
                f"{failure.get('label', '')}: {failure.get('error', '')}"
            )
        for hint in (res.get("next_step_hints") or [])[: _MAX_HINTS]:
            action = hint.get("action")
            if not isinstance(action, str):
                try:
                    action = json.dumps(action, ensure_ascii=False, default=str)
                except (TypeError, ValueError):
                    action = str(action)
            lines.append(
                f"  Next ({hint.get('kind', 'step')}): {hint.get('label', '')} "
                f"[{hint.get('app_id', '')}] {_clean_str(action, 120)}"
            )
        return lines

    if isinstance(result, dict) and result.get("mode") == "run":
        body = run_lines(result)
        text = "\n".join(
            [app_header("workflow", tab_label), ""] + request_lines + body
        )
    else:
        text = build_interface(
            "workflow",
            tab_label,
            request_lines,
            result,
            success_lines,
            'Not executed yet. Run execute with a recipe to fan out staged tabs.',
        )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    out = finalize_interface(out, was_truncated)
    return out


class WorkflowHandler(AppHandler):
    def generate_interface(
        self,
        params: dict,
        tab_label: Optional[str] = None,
    ) -> str:
        return generate_workflow_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        result = execute_workflow(
            recipe=params.get("recipe", "search_read_edit_test"),
            query=params.get("query", "") or "",
            search_path=params.get("searchPath", "") or "",
            file_path=params.get("filePath", "") or "",
            old_string=params.get("oldString", "") or "",
            new_string=params.get("newString", "") or "",
            test_command=params.get("testCommand", "") or "",
            steps_json=params.get("stepsJson", "") or "",
            max_steps=params.get("maxSteps", _DEFAULT_MAX_STEPS),
            max_chars=params.get("maxChars", _DEFAULT_MAX_CHARS),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=params.get("agent_id"),
            app_config=params.get("_app_config"),
            mode=params.get("mode", _DEFAULT_MODE),
            stop_on_error=params.get("stopOnError", True),
            app_tab_mgr=self.ctx._app_tab_mgr,
            agent_app_mgr=self.ctx._agent_app_mgr,
        )
        tab_label = params.get("_tab_label") or params.get("tab_label")
        mode = str(params.get("mode") or _DEFAULT_MODE).strip().lower()
        if tab_label and (result.get("success") or result.get("mode") == "run" or mode == "run"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            tab_params = {"result": stored}
            if result.get("mode") == "run":
                tab_params["mode"] = "run"
                tab_params["recipe"] = result.get("recipe") or "custom"
            result["_update_tabs"] = [
                {
                    "app_id": "workflow",
                    "tab_label": tab_label,
                    "params": tab_params,
                }
            ]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "Ran workflow"
        return f"workflow failed: {result.get('error', 'unknown error')}"
