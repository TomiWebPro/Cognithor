MANIFEST = {
    "app_id": "rollback_plan",
    "name": "Rollback Plan",
    "description": (
        "Read-only compensation planner for composed runs: from a capped step "
        "list, an optional effect_audit report and an optional undo_table "
        "override, build the reverse-order undo plan from fail_at back to the "
        "start, classifying each undo as none/restore/inverse/manual, with "
        "manual_steps, auto_count, point_of_no_return, reversible and ready "
        "flags and ready-to-paste run_checkpoint / branch_gate / handoff_card "
        "params. Stdlib, tab-state, no execution, no I/O."
    ),
    "version": "1.0.0",
    "author": "media",
    "icon": "↩️",
    "parameters": [
        {"name": "op", "type": "string", "description": "plan|clear (default plan).", "required": False, "default": "plan", "enum": ["plan", "clear"]},
        {
            "name": "steps",
            "type": "list",
            "description": (
                "List (or JSON string) of {label,app_id?,op?,params?} steps - "
                "the workflow/plan_validate convention. params may carry prior "
                "(old content) or undo (inverse patch)."
            ),
            "required": False,
            "default": [],
        },
        {
            "name": "effect_report",
            "type": "object",
            "description": (
                "Optional effect_audit-shaped result (rows[{label,effect,"
                "idempotent}], point_of_no_return, non_idempotent). Accepts a "
                "JSON string too. Without it a minimal built-in effect table is used."
            ),
            "required": False,
            "default": {},
        },
        {
            "name": "undo_table",
            "type": "object",
            "description": (
                "Optional override map {'app.op': 'manual'|'restore'|'inverse' "
                "or an undo op string} applied on top of the built-in rules."
            ),
            "required": False,
            "default": {},
        },
        {
            "name": "fail_at",
            "type": "string",
            "description": "Label of the step that failed. Defaults to point_of_no_return when present, else the last step.",
            "required": False,
            "default": "",
        },
        {"name": "max_steps", "type": "integer", "description": "Max steps considered (1-60).", "required": False, "default": 30},
        {"name": "max_rows", "type": "integer", "description": "Max undo rows emitted (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "description": "Per reason/params char cap (1-500).", "required": False, "default": 240},
        {"name": "timeout_seconds", "type": "integer", "description": "Soft wall-clock budget for the plan (hard cap 30).", "required": False, "default": 5},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a step list was parsed and an undo plan was emitted.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "step_count", "type": "integer", "description": "Steps in the input plan.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped reverse-order [{step,app_id,effect,undo_kind,undo_params?,reason}] rows from fail_at (exclusive) back to the first step.", "required": False},
        {"name": "manual_steps", "type": "list", "description": "Capped labels whose undo_kind is manual (no safe automated inverse).", "required": False},
        {"name": "auto_count", "type": "integer", "description": "Rows with undo_kind restore or inverse (automated undo available).", "required": False},
        {"name": "point_of_no_return", "type": "string", "description": "The effect report's point_of_no_return label, or empty.", "required": False},
        {"name": "reversible", "type": "boolean", "description": "True when every step before fail_at has an automated undo (no manual steps).", "required": True},
        {"name": "ready", "type": "boolean", "description": "True when the plan is non-empty and has an automated undo with no manual steps.", "required": False},
        {"name": "plan_params", "type": "string", "description": "Capped ready-to-paste run_checkpoint.save params carrying the undo rows as steps.", "required": False},
        {"name": "gate_params", "type": "string", "description": "Capped ready-to-paste branch_gate.set params gating continuation on manual_steps being cleared by a human.", "required": False},
        {"name": "focus_hint", "type": "string", "description": "Capped ready-to-paste handoff_card.set / read_from_file hint for the first manual step's params.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when steps/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty/malformed steps, unknown fail_at, bad op/caps/undo_table.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that planned the rollback (runner-injected).", "required": False},
    ],
    "config_schema": [
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Max steps considered (1-60).", "required": False, "default": 30},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Max undo rows emitted (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per reason/params cap (1-500).", "required": False, "default": 240},
    ],
}
