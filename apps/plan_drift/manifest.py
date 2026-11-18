MANIFEST = {
    "app_id": "plan_drift",
    "name": "Plan Drift",
    "description": (
        "Compose-loop plan-vs-actual adherence auditor: align a planned step list "
        "with an execution trace by label, classify matched/out_of_order/skipped/"
        "added steps, emit an adherence score, a drifted flag, the first divergence "
        "and a ready-to-paste branch_gate/failure_recovery/run_checkpoint handoff "
        "when drifted (or a goal_gate.capture + context_audit handoff when the plan "
        "was followed). Stdlib, tab-state, no I/O, no execution."
    ),
    "version": "1.0.0",
    "author": "media",
    "icon": "🧭",
    "parameters": [
        {
            "name": "op",
            "type": "string",
            "description": "set_plan|set_actual|analyze|list|clear (default analyze).",
            "required": False,
            "default": "analyze",
            "enum": ["set_plan", "set_actual", "analyze", "list", "clear"],
        },
        {
            "name": "name",
            "type": "string",
            "description": "Named plan/trace pair for set/analyze/list/clear; default 'default'.",
            "required": False,
            "default": "default",
        },
        {
            "name": "plan_json",
            "type": "string",
            "description": (
                "Planned steps: JSON list of {label,app_id?,params?} or {steps:[...]} "
                "(plan_validate/workflow shape). Accepts a native list too."
            ),
            "required": False,
            "default": "[]",
        },
        {
            "name": "actual_json",
            "type": "string",
            "description": (
                "Actual trace: JSON list of {label,app_id?,status?,turn?} or {steps:[...]} "
                "(run_log/stage_digest shape). Accepts a native list too."
            ),
            "required": False,
            "default": "[]",
        },
        {
            "name": "match_mode",
            "type": "string",
            "description": "label|app_and_label step alignment (default label).",
            "required": False,
            "default": "label",
            "enum": ["label", "app_and_label"],
        },
        {
            "name": "count_reorder",
            "type": "boolean",
            "description": "Count order changes as drift (default true).",
            "required": False,
            "default": True,
        },
        {
            "name": "ignore_labels",
            "type": "string",
            "description": "JSON list of step labels to ignore (bookkeeping steps), default [].",
            "required": False,
            "default": "[]",
        },
        {"name": "max_steps", "type": "integer", "description": "Max steps consumed per side (1-60).", "required": False, "default": 30},
        {"name": "max_rows", "type": "integer", "description": "Max alignment rows emitted (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "description": "Per label/reason/hint char cap (1-500).", "required": False, "default": 240},
        {"name": "timeout_seconds", "type": "integer", "description": "Soft wall-clock budget for analyze (hard cap 30).", "required": False, "default": 5},
        {
            "name": "state_json",
            "type": "string",
            "description": "Optional state seed/transplant for named plan/trace pairs (self-tab authoritative).",
            "required": False,
            "default": "",
        },
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op completed (drifted is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Named plan/trace pair used/affected.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{label,planned_index,actual_index,app,verdict,reason}] rows in plan order, then added steps.", "required": False},
        {"name": "counts", "type": "object", "description": "{matched,out_of_order,skipped,added,planned,actual} counts.", "required": False},
        {"name": "adherence", "type": "float", "description": "matched-in-order / max(1, planned steps after ignores), 0-1.", "required": False},
        {"name": "drifted", "type": "boolean", "description": "True when any skipped, added or out_of_order step exists.", "required": True},
        {"name": "first_divergence", "type": "object", "description": "First non-matched {label,verdict,reason} in plan order, or null.", "required": False},
        {"name": "skipped", "type": "list", "description": "Planned labels with no matching actual step.", "required": False},
        {"name": "added", "type": "list", "description": "Actual labels with no matching planned step.", "required": False},
        {"name": "next_action", "type": "string", "description": "Ready-to-paste branch_gate/failure_recovery/run_checkpoint/context_audit sketch when drifted, or goal_gate.capture + context_audit when not.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when steps/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, empty steps, bad op/caps/match_mode.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the auditor (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Tab-authoritative {name:{plan,actual}} state (round-trip).", "required": False},
    ],
    "config_schema": [
        {"name": "match_mode", "type": "string", "label": "Match Mode", "description": "label|app_and_label step alignment.", "required": False, "default": "label"},
        {"name": "count_reorder", "type": "boolean", "label": "Count Reorder", "description": "Count order changes as drift.", "required": False, "default": True},
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Max steps consumed per side (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per text/hint char cap (1-500).", "required": False, "default": 240},
    ],
}
