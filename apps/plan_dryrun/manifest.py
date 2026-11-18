MANIFEST = {
    "app_id": "plan_dryrun",
    "name": "Plan Dry Run",
    "description": (
        "Read-only whole-plan data-flow rehearsal: expand {{label.field}} tokens "
        "in a workflow step list from sample/produced values, check types, emit "
        "a capped per-step trace, dry_ok, first_failure, issues and a ready-to-"
        "paste workflow_params sketch when clean. Offline, stdlib, no I/O."
    ),
    "version": "1.0.0",
    "author": "media",
    "icon": "🧪",
    "parameters": [
        {"name": "steps", "type": "string", "description": "JSON string list of {app_id, tab_label?, params?} (recipe_book.export stepsJson); a list is also accepted.", "required": False},
        {"name": "samples_json", "type": "string", "description": "JSON object {label: {field: value}} of sample outputs keyed by producing step's tab_label.", "required": False, "default": "{}"},
        {"name": "produces_json", "type": "string", "description": "JSON object {label: {field: type}} declaring fields each label produces (typed placeholders when no sample).", "required": False, "default": "{}"},
        {"name": "schema_json", "type": "string", "description": "JSON object {app_id: {param: type}} optional param type contract (string|integer|number|boolean|list|object).", "required": False, "default": "{}"},
        {"name": "strict", "type": "boolean", "description": "Unresolved token or type mismatch forces dry_ok=false (default true).", "required": False, "default": True},
        {"name": "max_steps", "type": "integer", "description": "Max steps rehearsed (1-30).", "required": False, "default": 12},
        {"name": "max_issues", "type": "integer", "description": "Max issue rows retained (1-40).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Total steps JSON cap (max 20000).", "required": False, "default": 4000},
        {"name": "max_value_chars", "type": "integer", "description": "Per resolved-param/issue text cap (1-200).", "required": False, "default": 80},
        {"name": "timeout_seconds", "type": "integer", "description": "Soft wall-clock budget for rehearsal (hard cap 30).", "required": False, "default": 5},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a plan was parsed and rehearsed (dry_ok may be false).", "required": True},
        {"name": "dry_ok", "type": "boolean", "description": "True when no error-severity issue fired (safe to paste into workflow).", "required": True},
        {"name": "step_count", "type": "integer", "description": "Steps rehearsed.", "required": False},
        {"name": "resolved_count", "type": "integer", "description": "Tokens successfully substituted from samples/produced values.", "required": False},
        {"name": "issue_count", "type": "integer", "description": "Issue rows retained.", "required": False},
        {"name": "trace", "type": "list", "description": "Capped [{step, app_id, resolved_params, resolved, issues}] rows, in plan order.", "required": False},
        {"name": "issues", "type": "list", "description": "Capped [{step, app_id, param, token, reason, severity}] rows.", "required": False},
        {"name": "first_failure", "type": "integer", "description": "1-based step of the first error-severity issue, or 0.", "required": False},
        {"name": "workflow_params", "type": "string", "description": "Capped JSON {steps} ready for workflow(recipe=custom) when dry_ok, else empty.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when steps/issues/values were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty/malformed steps, non-list/non-dict entries or bad sample/produce/schema JSON.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the rehearsal (runner-injected).", "required": False},
    ],
    "config_schema": [
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Maximum steps rehearsed (1-30).", "required": False, "default": 12},
        {"name": "max_issues", "type": "integer", "label": "Max Issues", "description": "Maximum issue rows retained (1-40).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Cap on steps JSON parsed (max 20000).", "required": False, "default": 4000},
    ],
}
