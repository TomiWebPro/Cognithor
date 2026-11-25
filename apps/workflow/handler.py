from __future__ import annotations

import json
import re
import time
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_text, truncate_lines
from core.app.app_manager import AppHandler

_DEFAULT_MAX_STEPS = 8
_HARD_MAX_STEPS = 8
_DEFAULT_MAX_CHARS = 6000
_HARD_MAX_CHARS = 12000
_DEFAULT_TIMEOUT = 10
_HARD_TIMEOUT = 60
_STEP_STR_CHARS = 200
_INTERFACE_LINES = 48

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
) -> dict:
    max_steps = _clamp_int(max_steps, _DEFAULT_MAX_STEPS, 1, _HARD_MAX_STEPS)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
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
        "past_action_summary": (
            f"Workflow '{recipe}' fanned out {len(selected)} step(s): {chain}"
            + (f", rejected {len(rejected)}" if rejected else "")
            + (" (truncated)" if truncated else "")
        ),
    }


def generate_workflow_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")

    agent = params.get("agent_id") or ""
    recipe = params.get("recipe", "search_read_edit_test")
    request_lines = []
    if agent:
        request_lines.append(f"  Agent: {agent}")
    request_lines.append(f"  Recipe: {recipe}")
    if params.get("query"):
        request_lines.append(f"  Query: {_clean_str(params.get('query'), 80)}")
    if params.get("filePath"):
        request_lines.append(f"  File: {_clean_str(params.get('filePath'), 120)}")
    if recipe == "custom" and params.get("stepsJson"):
        request_lines.append(f"  stepsJson: {_clean_str(params.get('stepsJson'), 120)}")

    def success_lines(res: dict):
        lines = [
            f"  Recipe: {res.get('recipe', recipe)}",
            f"  Tabs opened: {res.get('opened_tabs', 0)}" + ("  (truncated)" if res.get("truncated") else ""),
            "  Stages:",
        ]
        for step in res.get("steps", []):
            lines.append(f"    {step['index']}. {step['app_id']}  ({step.get('tab_label', '')})")
        for rej in res.get("rejected", []):
            lines.append(
                f"    {rej.get('index', '?')}. {rej.get('app_id') or '(invalid app_id)'}  "
                f"(rejected: {rej.get('reason', 'policy')})"
            )
        plan = res.get("plan", "")
        if plan:
            lines.append("")
            for line in plan.splitlines()[:14]:
                lines.append(f"  {line}")
        return lines

    text = build_interface(
        "workflow",
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Run execute with a recipe to fan out staged tabs.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated output" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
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
        )
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [
                {
                    "app_id": "workflow",
                    "tab_label": tab_label,
                    "params": {"result": stored},
                }
            ]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "Ran workflow"
        return f"workflow failed: {result.get('error', 'unknown error')}"
