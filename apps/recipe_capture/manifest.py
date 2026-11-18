MANIFEST = {
    "app_id": "recipe_capture",
    "name": "Recipe Capture",
    "description": (
        "Read-only compose-loop run-to-recipe synthesizer: from a run_log "
        "report (+ optional handoff values / contract ledger) emit a "
        "recipe_book-shaped step list with {{label.field}} tokens, gaps and "
        "ready-to-paste recipe_book.save / plan_validate params. No I/O."
    ),
    "version": "1.0.0",
    "author": "media",
    "icon": "📼",
    "parameters": [
        {
            "name": "op",
            "type": "string",
            "description": "capture|clear (default capture).",
            "required": False,
            "default": "capture",
            "enum": ["capture", "clear"],
        },
        {
            "name": "run_json",
            "type": "object",
            "description": (
                "run_log report or JSON string: "
                "{steps:[{step,app_id,status,summary,tab_ref}], goal?, status?}."
            ),
            "required": False,
        },
        {
            "name": "handoff_json",
            "type": "object",
            "description": "Optional handoff_card values {name: value} used to recover/tokenize params.",
            "required": False,
            "default": {},
        },
        {
            "name": "contract_json",
            "type": "object",
            "description": "Optional contract_ledger shape map {app_id: {accepts:[...], produces:[...]}}.",
            "required": False,
            "default": {},
        },
        {"name": "name", "type": "string", "description": "Recipe name for the ready-to-paste recipe_book.save params.", "required": False, "default": "captured"},
        {"name": "title", "type": "string", "description": "Human-readable recipe title.", "required": False, "default": ""},
        {
            "name": "param_mode",
            "type": "string",
            "description": "tokenize|literal|both (default tokenize): how recovered params are emitted.",
            "required": False,
            "default": "tokenize",
            "enum": ["tokenize", "literal", "both"],
        },
        {"name": "only_ok", "type": "boolean", "description": "Only include run steps with status ok (default true).", "required": False, "default": True},
        {"name": "max_steps", "type": "integer", "description": "Maximum recipe steps kept (1-12).", "required": False, "default": 8},
        {"name": "max_chars", "type": "integer", "description": "Per param/value/hint char cap (1-500).", "required": False, "default": 300},
        {"name": "timeout_seconds", "type": "integer", "description": "Soft wall-clock budget for capture (hard cap 30).", "required": False, "default": 5},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a run report was parsed (a gapped recipe is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Recipe name used in the hand-off.", "required": False},
        {"name": "title", "type": "string", "description": "Recipe title used in the hand-off.", "required": False},
        {"name": "step_count", "type": "integer", "description": "Steps in the captured recipe.", "required": False},
        {"name": "token_count", "type": "integer", "description": "Number of {{label.field}} tokens created.", "required": False},
        {"name": "steps", "type": "list", "description": "Capped [{app_id, tab_label, params, source}] recipe steps.", "required": False},
        {"name": "tokens", "type": "list", "description": "Capped [{token, from_step, field}] rows created.", "required": False},
        {"name": "gaps", "type": "list", "description": "Capped [{step, app_id, reason, hint}] steps with unrecovered params.", "required": False},
        {"name": "recipe_json", "type": "string", "description": "Capped recipe_book-shaped JSON of the steps.", "required": False},
        {"name": "recipe_params", "type": "string", "description": "Ready-to-paste recipe_book.save params {op:'save',name,title,steps}.", "required": False},
        {"name": "validate_params", "type": "string", "description": "Ready-to-paste plan_validate params carrying the captured steps.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when steps/tokens/gaps/text were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed run_json, empty name or no usable steps.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the capture (runner-injected).", "required": False},
    ],
    "config_schema": [
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Maximum recipe steps kept (1-12).", "required": False, "default": 8},
        {"name": "max_chars", "type": "integer", "label": "Max Field Chars", "description": "Per param/value/hint char cap (1-500).", "required": False, "default": 300},
    ],
}
