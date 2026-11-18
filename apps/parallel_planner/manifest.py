MANIFEST = {
    "app_id": "parallel_planner",
    "name": "Parallel Planner",
    "description": (
        "Read-only dependency-wave planner for composed runs: extract "
        "{{label.field}} consumption tokens from a step list, build "
        "producer->consumer edges, detect cycles and write-write conflicts, "
        "assign Kahn dependency levels and emit parallel-safe workflow fan-out "
        "waves, a serialized list, unresolved tokens, counts, a ready flag and "
        "ready-to-paste workflow + stage_digest params. No execution, no I/O."
    ),
    "version": "1.0.0",
    "author": "media",
    "icon": "🧵",
    "parameters": [
        {
            "name": "op",
            "type": "string",
            "description": "plan|clear (default plan).",
            "required": False,
            "default": "plan",
            "enum": ["plan", "clear"],
        },
        {
            "name": "steps",
            "type": "list",
            "description": (
                "[{label, app_id?, params?, produces?:[field], consumes?:['label.field']}]. "
                "A JSON string is also accepted."
            ),
            "required": False,
        },
        {
            "name": "produces",
            "type": "object",
            "description": (
                "Optional top-level {label: [field]} map for steps that omit "
                "per-step produces. A JSON string is also accepted."
            ),
            "required": False,
        },
        {"name": "max_steps", "type": "integer", "description": "Max steps consumed (1-60).", "required": False, "default": 30},
        {"name": "max_waves", "type": "integer", "description": "Max waves emitted (1-60).", "required": False, "default": 30},
        {"name": "max_rows", "type": "integer", "description": "Max wave/step/unresolved rows (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "description": "Per label/token/sketch char cap (1-500).", "required": False, "default": 240},
        {"name": "timeout_seconds", "type": "integer", "description": "Soft wall-clock budget for planning (hard cap 30).", "required": False, "default": 5},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a step list was parsed and a plan emitted (a cycle/unresolved result is a valid finding).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "step_count", "type": "integer", "description": "Steps consumed.", "required": False},
        {"name": "wave_count", "type": "integer", "description": "Parallel waves emitted.", "required": False},
        {"name": "sequential_steps", "type": "integer", "description": "Number of steps (the serial baseline).", "required": False},
        {"name": "wave_steps", "type": "integer", "description": "Steps actually scheduled in waves.", "required": False},
        {"name": "saved_slots", "type": "integer", "description": "sequential_steps - wave_count (throughput saved).", "required": False},
        {"name": "ready", "type": "boolean", "description": "True when no cycles, no unresolved tokens and no write-write conflicts.", "required": True},
        {"name": "waves", "type": "list", "description": "Capped [{wave, labels, reason}] groups safe to fan out together.", "required": False},
        {"name": "serialized", "type": "list", "description": "Capped labels forced serial due to a write-write conflict.", "required": False},
        {"name": "unresolved", "type": "list", "description": "Capped {{label.field}} tokens with no matching producer.", "required": False},
        {"name": "cycles", "type": "list", "description": "Capped label cycles detected in the dependency graph.", "required": False},
        {"name": "workflow_params", "type": "string", "description": "Capped ready-to-paste workflow fan-out params for wave 1 (or a 'resolve cycle/unresolved first' hint).", "required": False},
        {"name": "digest_params", "type": "string", "description": "Capped ready-to-paste stage_digest.collect params for the wave labels.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when steps/waves/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty/malformed steps, duplicate labels, invalid op or bad caps.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the plan (runner-injected).", "required": False},
    ],
    "config_schema": [
        {"name": "max_waves", "type": "integer", "label": "Max Waves", "description": "Maximum waves emitted (1-60).", "required": False, "default": 30},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum wave/step rows (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per label/token char cap (1-500).", "required": False, "default": 240},
    ],
}
