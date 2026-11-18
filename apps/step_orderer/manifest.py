MANIFEST = {
    "app_id": "step_orderer",
    "name": "Step Orderer",
    "description": (
        "Read-only dependency-ordering gate for composed runs: from a step list "
        "and a declared produces map, extract {{label.field}} consumption tokens, "
        "build producer->consumer edges, topologically sort with a stable "
        "tie-break, and emit ordered_steps ready for plan_validate/workflow plus "
        "moves with reasons, unresolved tokens, cycles and a ready flag. No I/O."
    ),
    "version": "1.0.0",
    "author": "media",
    "icon": "🔀",
    "parameters": [
        {
            "name": "op",
            "type": "string",
            "description": "order|clear (default order).",
            "required": False,
            "default": "order",
            "enum": ["order", "clear"],
        },
        {
            "name": "steps",
            "type": "list",
            "description": (
                "Step list [{app_id, tab_label?, params?, _produces?}] from "
                "recipe_book.export/plan_validate. A JSON string is also accepted."
            ),
            "required": False,
        },
        {
            "name": "produces",
            "type": "object",
            "description": (
                "Optional {tab_label: [field, ...]} map of fields each step "
                "produces; '*' is a wildcard. Per-step _produces also accepted. "
                "A JSON string is also accepted."
            ),
            "required": False,
        },
        {
            "name": "seed_fields",
            "type": "list",
            "description": (
                "Fields available before step 1 (e.g. handoff_card names); tokens "
                "naming these are never 'unresolved'."
            ),
            "required": False,
        },
        {
            "name": "stable",
            "type": "boolean",
            "description": "Preserve original order when no dependency forces a move (default true).",
            "required": False,
            "default": True,
        },
        {
            "name": "max_steps",
            "type": "integer",
            "description": "Max steps consumed (1-50).",
            "required": False,
            "default": 20,
        },
        {
            "name": "max_rows",
            "type": "integer",
            "description": "Max rows per list output (1-50).",
            "required": False,
            "default": 20,
        },
        {
            "name": "max_chars",
            "type": "integer",
            "description": "Per token/reason/sketch char cap (1-1000).",
            "required": False,
            "default": 300,
        },
        {
            "name": "timeout_seconds",
            "type": "integer",
            "description": "Soft wall-clock budget for ordering (hard cap 30).",
            "required": False,
            "default": 5,
        },
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a step list was parsed and ordering ran (a cyclic/unresolved result is valid).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "ready", "type": "boolean", "description": "True when the steps were ordered without cycles or unresolved tokens.", "required": True},
        {"name": "ordered", "type": "boolean", "description": "True when the returned order differs from the input order.", "required": False},
        {"name": "step_count", "type": "integer", "description": "Steps consumed.", "required": False},
        {"name": "moved_count", "type": "integer", "description": "Number of steps whose position changed.", "required": False},
        {"name": "ordered_steps", "type": "string", "description": "Capped JSON step list in dependency order, ready for plan_validate/workflow; empty on a cycle.", "required": False},
        {"name": "moves", "type": "list", "description": "Capped [{app_id, from, to, reason}] rows for steps that moved.", "required": False},
        {"name": "unresolved", "type": "list", "description": "Capped tokens with no producer and no seed, each {token, step, reason}.", "required": False},
        {"name": "cycles", "type": "list", "description": "Capped lists of step labels forming a dependency cycle, or empty.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{from, to, app_id, tab_label, consumes, produces}] rows, one per input step.", "required": False},
        {"name": "next_hint", "type": "string", "description": "Ready-to-paste plan_validate.params sketch when ready, else a short fix hint.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when steps/rows/tokens/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty/malformed steps, a step missing app_id or an invalid op.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the ordering (runner-injected).", "required": False},
    ],
    "config_schema": [
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Maximum steps consumed (1-50).", "required": False, "default": 20},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum rows per list output (1-50).", "required": False, "default": 20},
        {"name": "stable", "type": "boolean", "label": "Stable Order", "description": "Preserve input order where no dependency forces a move.", "required": False, "default": True},
    ],
}
