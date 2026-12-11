from __future__ import annotations
"""workflow - compose a multi-app pipeline (split: stage/run live in modes_*, issue #349)."""
import json
from typing import Optional
from apps._lib.interface import app_header, build_interface, tab_result
from apps._lib.output import finalize_interface, truncate_lines
from apps.workflow._shared import (
    _DEFAULT_MAX_CHARS,
    _DEFAULT_MAX_STEPS,
    _DEFAULT_MODE,
    _DEFAULT_TIMEOUT,
    _HARD_MAX_CHARS,
    _HARD_MAX_STEPS,
    _HARD_TIMEOUT,
    _INTERFACE_LINES,
    _MAX_HINTS,
    _MODES,
    _bool_value,
    _clamp_int,
    _clean_str,
    _mode_value,
)
from apps.workflow.modes_run import _execute_run
from apps.workflow.modes_stage import execute_stage
from core.app.app_manager import AppHandler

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
    return execute_stage(
        recipe=recipe,
        query=query,
        search_path=search_path,
        file_path=file_path,
        old_string=old_string,
        new_string=new_string,
        test_command=test_command,
        steps_json=steps_json,
        max_steps=max_steps,
        max_chars=max_chars,
        timeout_seconds=timeout_seconds,
        agent_id=agent_id,
        app_config=app_config,
    )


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
