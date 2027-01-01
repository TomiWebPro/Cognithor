from __future__ import annotations
"""workflow run mode: bounded sequential executor (split from handler.py, issue #349)."""
import json
import time
from typing import Optional
from apps._lib.output import truncate_text
from apps.workflow._shared import *  # noqa: F401,F403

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
    handler = app_tab_mgr.get_handler(app_id)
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
    summary_clipped = False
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
        handler = app_tab_mgr.get_handler(step["app_id"])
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
        # A clipped summary only shortens what is displayed; the step itself ran
        # in full and later steps bind to its complete result, so it must not
        # turn a successful run into a failure.
        summary_clipped = summary_clipped or summary_truncated
        truncated = truncated or bind_truncated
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
        "truncated": truncated or summary_clipped,
        "dropped_steps": dropped,
        "error": error,
        "past_action_summary": _clean_str(summary_text, 200),
    }
