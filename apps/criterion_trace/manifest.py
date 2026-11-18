MANIFEST = {
    "app_id": "criterion_trace",
    "name": "Criterion Trace",
    "description": (
        "Read-only criterion-to-evidence tracer for composed runs: join a "
        "goal_gate criteria set to a run_log trace (plus step_check/handoff_card "
        "observations) by explicit links or field-token overlap, classify each "
        "criterion satisfied/partial/unsatisfied/unknown, emit a redo_queue and "
        "ready-to-paste run_checkpoint / failure_recovery / edit_plan / "
        "goal_gate repair handoffs. Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "media",
    "icon": "🔗",
    "parameters": [
        {
            "name": "op",
            "type": "string",
            "description": "trace|set_links|list|clear (default trace). trace scores supplied data; set_links stores explicit criterion->step ownership.",
            "required": False,
            "default": "trace",
            "enum": ["trace", "set_links", "list", "clear"],
        },
        {
            "name": "goal_json",
            "type": "string",
            "description": "goal_gate shape: {text?, criteria:[{id,condition,source?,field?,value?}]} (condition from eq/ne/contains/gt/lt/exists/non_empty/count_at_least).",
            "required": False,
            "default": "{}",
        },
        {
            "name": "trace_json",
            "type": "string",
            "description": "run_log shape: {run?, steps:[{step,app_id?,status?,summary?,fields?}]} in execution order.",
            "required": False,
            "default": "{}",
        },
        {
            "name": "checks_json",
            "type": "string",
            "description": "Optional step_check rows [{label,passed,issues?,binding?}] refining step status.",
            "required": False,
            "default": "[]",
        },
        {
            "name": "cards_json",
            "type": "string",
            "description": "Optional handoff_card values [{name,value}] supplying observed criterion fields.",
            "required": False,
            "default": "[]",
        },
        {
            "name": "links_json",
            "type": "string",
            "description": "Explicit {criterion_id:[step_label,...]} ownership map (op=set_links stores it; trace also accepts it inline).",
            "required": False,
            "default": "{}",
        },
        {
            "name": "min_overlap",
            "type": "integer",
            "description": "Min shared field-name tokens for an implicit criterion->step match (1-6, default 1).",
            "required": False,
            "default": 1,
        },
        {
            "name": "max_rows",
            "type": "integer",
            "description": "Max criterion/evidence rows emitted (1-40, default 20).",
            "required": False,
            "default": 20,
        },
        {
            "name": "max_chars",
            "type": "integer",
            "description": "Per evidence/reason char cap (1-400, default 180).",
            "required": False,
            "default": 180,
        },
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op completed (unmet criteria are a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{id,verdict,matched_steps,evidence,reason}] rows in criterion order.", "required": False},
        {"name": "counts", "type": "object", "description": "{satisfied,partial,unsatisfied,unknown} verdict counts.", "required": False},
        {"name": "done", "type": "boolean", "description": "True when every criterion is satisfied (no partial/unsatisfied/unknown).", "required": True},
        {"name": "score", "type": "float", "description": "satisfied / total criteria (0-1); never guesses a satisfied verdict.", "required": False},
        {"name": "redo_queue", "type": "list", "description": "Capped [{step,app_id,reason,criterion_ids}] in trace order for steps owning unsatisfied/partial criteria.", "required": False},
        {"name": "orphan_criteria", "type": "list", "description": "Capped criterion ids with no owning step (unknown ownership).", "required": False},
        {"name": "resume_hint", "type": "string", "description": "Ready-to-paste run_checkpoint.resume params for the first redo step.", "required": False},
        {"name": "recovery_hint", "type": "string", "description": "Ready-to-paste failure_recovery.decide params when the redo step has a failed status.", "required": False},
        {"name": "plan_hint", "type": "string", "description": "Ready-to-paste edit_plan params focusing the file/call site behind the redo step.", "required": False},
        {"name": "capture_hint", "type": "string", "description": "Ready-to-paste goal_gate.capture params to re-observe the corrected field after redo.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when criteria/steps/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, bad op/condition/caps, empty goal or trace.", "required": False},
    ],
    "config_schema": [
        {"name": "min_overlap", "type": "integer", "label": "Min Overlap", "description": "Min field-name tokens for an implicit criterion->step match (1-6).", "required": False, "default": 1},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Max criterion/evidence rows emitted (1-40).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per evidence/reason char cap (1-400).", "required": False, "default": 180},
    ],
}
