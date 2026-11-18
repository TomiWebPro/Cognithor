MANIFEST = {
    "app_id": "edit_plan",
    "name": "Edit Plan",
    "description": (
        "Deterministic pre-edit change-plan assembler for the coding loop: turn "
        "a change_impact briefing (plus optional call-site audit and changed "
        "paths) into a capped, ordered, resumable step list whose rows carry "
        "ready-to-paste read/edit/verify params and a next step. Stdlib, "
        "tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🗺️",
    "parameters": [
        {"name": "op", "type": "string", "description": "build|add|reorder|complete|list|get|clear (default build). build regenerates from inputs.", "required": False, "default": "build", "enum": ["build", "add", "reorder", "complete", "list", "get", "clear"]},
        {"name": "target", "type": "string", "description": "Target symbol/module name (echoed from change_impact).", "required": False, "default": ""},
        {"name": "strategy", "type": "string", "description": "signature|rename|delete|behavior — sets the edit action wording (default signature).", "required": False, "default": "signature", "enum": ["signature", "rename", "delete", "behavior"]},
        {"name": "impact_json", "type": "string", "description": "JSON change_impact briefing {definition, refs, importers, tests, risk, focus_hint, audit_params}.", "required": False, "default": "{}"},
        {"name": "call_sites_json", "type": "string", "description": "Optional JSON call_site_audit result used to refine caller steps.", "required": False, "default": "{}"},
        {"name": "changed_paths", "type": "string", "description": "Optional JSON list of changed paths (git diff --name-only / test_selector) for the verify step.", "required": False, "default": "[]"},
        {"name": "steps_json", "type": "string", "description": "JSON step list for op=add/reorder (explicit rows).", "required": False, "default": "[]"},
        {"name": "id", "type": "string", "description": "Step id for op=get/complete.", "required": False, "default": ""},
        {"name": "steps_state", "type": "string", "description": "Capped JSON seed/transplant of the step registry; wins over tab state when supplied.", "required": False},
        {"name": "max_steps", "type": "integer", "description": "Max steps retained (1-80, default 40).", "required": False, "default": 40},
        {"name": "max_chars", "type": "integer", "description": "Per param/reason char cap (1-1000, default 260).", "required": False, "default": 260},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the plan built or the registry op applied (empty plan is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "target", "type": "string", "description": "Target as resolved.", "required": False},
        {"name": "step_count", "type": "integer", "description": "Steps in the plan (capped).", "required": False},
        {"name": "done_count", "type": "integer", "description": "Steps marked done.", "required": False},
        {"name": "remaining", "type": "integer", "description": "Steps not done.", "required": False},
        {"name": "steps", "type": "list", "description": "Capped [{id, order, kind, file, line, action, why, params, verify, done}] rows in execution order.", "required": False},
        {"name": "next", "type": "dict", "description": "First incomplete step's {id, action, params} (empty when all done).", "required": False},
        {"name": "verify_params", "type": "dict", "description": "Ready-to-paste test_selector params {op:'map', paths:[...]} using changed_paths or derived files.", "required": False},
        {"name": "hint", "type": "string", "description": "Ready-to-paste change_impact params when impact_json was empty (empty otherwise).", "required": False},
        {"name": "overview", "type": "string", "description": "One-line plan_validate-shaped overview (step count, target, risk).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when steps/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, unknown op/id or a non-object briefing.", "required": False},
    ],
    "config_schema": [
        {"name": "strategy", "type": "string", "label": "Strategy", "description": "Edit action wording: signature|rename|delete|behavior.", "required": False, "default": "signature"},
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Maximum steps retained (1-80).", "required": False, "default": 40},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per param/reason char cap (1-1000).", "required": False, "default": 260},
    ],
}
