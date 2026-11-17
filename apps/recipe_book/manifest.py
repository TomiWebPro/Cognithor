MANIFEST = {
    "app_id": "recipe_book",
    "name": "Recipe Book",
    "description": (
        "Per-agent library of named multi-app recipes held in tab state: "
        "save/list/load/export/delete/clear workflow-compatible step lists. "
        "export emits a capped stepsJson string ready for workflow(recipe=custom), "
        "so composed pipelines are reusable and human-inspectable. No I/O."
    ),
    "version": "1.0.0",
    "author": "media",
    "icon": "📒",
    "parameters": [
        {
            "name": "op",
            "type": "string",
            "description": "save|list|load|export|delete|clear (default list).",
            "required": False,
            "default": "list",
            "enum": ["save", "list", "load", "export", "delete", "clear"],
        },
        {"name": "name", "type": "string", "description": "Recipe name for save/load/export/delete.", "required": False, "default": ""},
        {"name": "title", "type": "string", "description": "Optional display title for op=save.", "required": False, "default": ""},
        {
            "name": "steps",
            "type": "list",
            "description": "List of {app_id, tab_label?, params?} steps for op=save (JSON string also accepted).",
            "required": False,
            "default": [],
        },
        {
            "name": "recipes",
            "type": "list",
            "description": "Seed {name, title, steps} list used when no recipes are held.",
            "required": False,
            "default": [],
        },
        {"name": "max_recipes", "type": "integer", "description": "Max saved recipes (hard cap 20).", "required": False, "default": 10},
        {"name": "max_steps", "type": "integer", "description": "Steps per recipe (hard cap 8, matches workflow).", "required": False, "default": 8},
        {"name": "max_chars", "type": "integer", "description": "Character cap on exported stepsJson (hard cap 12000).", "required": False, "default": 6000},
        {"name": "timeout_seconds", "type": "integer", "description": "Soft wall-clock budget for the operation (hard cap 30).", "required": False, "default": 5},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "recipes", "type": "list", "description": "Capped [{name, title, step_count}] summaries.", "required": False},
        {"name": "recipe_count", "type": "integer", "description": "Number of saved recipes.", "required": False},
        {"name": "loaded", "type": "list", "description": "Steps of the loaded/named recipe.", "required": False},
        {"name": "steps_json", "type": "string", "description": "Capped stepsJson string for workflow(recipe=custom).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "Whether recipes, steps or JSON were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty name, unknown recipe or invalid op/steps.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the op (runner-injected).", "required": False},
        {"name": "recipe_state", "type": "object", "description": "Full {name: {title, steps}} state (per-agent/per-tab); pass it back as `recipe_state` for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "max_recipes", "type": "integer", "label": "Max Recipes", "description": "Maximum saved recipes (1-20).", "required": False, "default": 10},
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Maximum steps per recipe (1-8).", "required": False, "default": 8},
    ],
}
