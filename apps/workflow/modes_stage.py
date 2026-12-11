from __future__ import annotations
"""workflow stage mode: built-in/custom recipes fanned out as tabs (split from handler.py, issue #349)."""
import json
import time
from typing import Optional
from apps._lib.output import mark_truncated, truncate_text
from apps.workflow._shared import *  # noqa: F401,F403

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


def execute_stage(
    recipe: str,
    query: str,
    search_path: str,
    file_path: str,
    old_string: str,
    new_string: str,
    test_command: str,
    steps_json: str,
    max_steps: int,
    max_chars: int,
    timeout_seconds: int,
    agent_id: Optional[str],
    app_config: Optional[dict],
) -> dict:
    """Stage one recipe as tabs for human rehearsal (no execution)."""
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
