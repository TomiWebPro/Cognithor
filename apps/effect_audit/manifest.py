MANIFEST = {
    "app_id": "effect_audit",
    "name": "Effect Audit",
    "description": (
        "Read-only side-effect classifier and rollback-safety planner for "
        "composed runs: classify each step as read_only/guarded_write/"
        "external_effect/irreversible, flag non-idempotent steps, find the "
        "earliest point_of_no_return, and emit counts, a replay_safe flag and "
        "ready-to-paste run_checkpoint / failure_recovery / branch_gate params. "
        "Stdlib, tab-state, no execution, no I/O."
    ),
    "version": "1.0.0",
    "author": "media",
    "icon": "☣",
    "parameters": [
        {
            "name": "op",
            "type": "string",
            "description": "audit|clear (default audit).",
            "required": False,
            "default": "audit",
            "enum": ["audit", "clear"],
        },
        {
            "name": "steps",
            "type": "list",
            "description": (
                "List (or JSON string) of {label, app_id?, op?, params?, "
                "confirm?} steps - the workflow/plan_validate convention."
            ),
            "required": False,
            "default": [],
        },
        {
            "name": "effect_table",
            "type": "object",
            "description": (
                "Optional override map {app_id_or_'app.op': "
                "'read_only'|'guarded_write'|'external_effect'|'irreversible'} "
                "applied on top of the built-in table."
            ),
            "required": False,
            "default": {},
        },
        {"name": "name", "type": "string", "description": "Run name used in ready-to-paste checkpoint params.", "required": False, "default": "audited_run"},
        {"name": "max_steps", "type": "integer", "description": "Max steps audited (1-60).", "required": False, "default": 30},
        {"name": "max_rows", "type": "integer", "description": "Max rows emitted (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "description": "Per label/reason char cap (1-500).", "required": False, "default": 240},
        {"name": "timeout_seconds", "type": "integer", "description": "Soft wall-clock budget for the audit (hard cap 30).", "required": False, "default": 5},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a step list was parsed and an effect report emitted.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "step_count", "type": "integer", "description": "Steps audited.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{label,app_id,effect,reason,idempotent,confirm}] rows in step order.", "required": False},
        {"name": "counts", "type": "object", "description": "{read_only,guarded_write,external_effect,irreversible}.", "required": False},
        {"name": "non_idempotent", "type": "list", "description": "Capped labels of steps that must not be blindly replayed.", "required": False},
        {"name": "point_of_no_return", "type": "string", "description": "Label of the earliest irreversible/external step, or empty.", "required": False},
        {"name": "replay_safe", "type": "boolean", "description": "True when no step is irreversible or external (only read_only/guarded_write).", "required": True},
        {"name": "replay_safe_prefix", "type": "list", "description": "Capped labels up to but not including the point_of_no_return.", "required": False},
        {"name": "checkpoint_params", "type": "string", "description": "Capped ready-to-paste run_checkpoint.save params carrying the step list.", "required": False},
        {"name": "recovery_params", "type": "string", "description": "Capped ready-to-paste failure_recovery policy (no retry for external/irreversible steps).", "required": False},
        {"name": "branch_params", "type": "string", "description": "Capped ready-to-paste branch_gate.set over the point_of_no_return label.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when steps/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty/malformed steps, bad op/caps or invalid effect_table value.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the audit (runner-injected).", "required": False},
    ],
    "config_schema": [
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Max steps audited (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per label/reason cap (1-500).", "required": False, "default": 240},
    ],
}
