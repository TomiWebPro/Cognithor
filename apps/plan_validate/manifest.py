MANIFEST = {
    "app_id": "plan_validate",
    "name": "Plan Validate",
    "description": (
        "Read-only pre-flight validator for recipe/workflow step lists: check "
        "app_ids against an allowlist, param shapes against an optional schema, "
        "flag duplicate/unbound steps, enforce caps, and emit a valid flag, "
        "capped issues and a workflow_params sketch. No execution or I/O."
    ),
    "version": "1.0.0",
    "author": "media",
    "icon": "✅",
    "parameters": [
        {
            "name": "steps",
            "type": "string",
            "description": "JSON string list of {app_id, tab_label?, params?} (e.g. recipe_book.export stepsJson); a list is also accepted.",
            "required": False,
            "default": "",
        },
        {
            "name": "known_apps",
            "type": "list",
            "description": "Allowlist of valid app_ids; unknown_app issues are skipped when empty.",
            "required": False,
            "default": [],
        },
        {
            "name": "param_schema",
            "type": "object",
            "description": "Optional {app_id: {param: 'string'|'integer'|'boolean'|'list'|'object'|'number'}} type map.",
            "required": False,
            "default": {},
        },
        {
            "name": "strict",
            "type": "boolean",
            "description": "Treat unknown_app/bad_param as errors that force valid=false (default true).",
            "required": False,
            "default": True,
        },
        {"name": "max_steps", "type": "integer", "description": "Max steps validated (1-30).", "required": False, "default": 12},
        {"name": "max_issues", "type": "integer", "description": "Max issue rows retained (1-30).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "description": "Total steps JSON cap (max 20000).", "required": False, "default": 4000},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the validator (runner-injected).", "required": False, "default": ""},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a step list was parsed and validated.", "required": True},
        {"name": "valid", "type": "boolean", "description": "True when no error-severity issues were found (safe to run in workflow).", "required": True},
        {"name": "issues", "type": "list", "description": "Capped [{step, severity, app_id, reason}] rows.", "required": False},
        {"name": "issue_count", "type": "integer", "description": "Number of issues retained.", "required": False},
        {"name": "step_count", "type": "integer", "description": "Number of steps inspected.", "required": False},
        {"name": "normalized_steps", "type": "list", "description": "Capped sanitised steps that were validated.", "required": False},
        {"name": "workflow_params", "type": "string", "description": "Capped JSON {steps: normalized_steps} ready to paste into workflow(recipe=custom) when valid, else empty.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty/malformed steps JSON, non-list or non-dict step entries.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when steps, issues or chars were capped.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the validator (runner-injected).", "required": False},
    ],
    "config_schema": [
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Maximum steps validated (1-30).", "required": False, "default": 12},
        {"name": "max_issues", "type": "integer", "label": "Max Issues", "description": "Maximum issue rows retained (1-30).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Cap on steps JSON parsed (max 20000).", "required": False, "default": 4000},
    ],
}
