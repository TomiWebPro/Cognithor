MANIFEST = {
    "app_id": "run_checkpoint",
    "name": "Run Checkpoint",
    "description": (
        "Per-agent tab-state checkpoint/resume ledger for composed runs: save "
        "named runs (step list + completed ids + optional handoff cards), "
        "list/get them, and resume by emitting the first uncompleted step as "
        "ready-to-paste params. Offline, stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔖",
    "parameters": [
        {"name": "op", "type": "string", "description": "save|list|get|resume|clear (default resume).", "required": False, "default": "resume", "enum": ["save", "list", "get", "resume", "clear"]},
        {"name": "run_id", "type": "string", "description": "Named run (default 'default').", "required": False, "default": "default"},
        {"name": "steps_json", "type": "string", "description": "JSON array of step ids or {app_id, params?, tab_label?} for the full run.", "required": False},
        {"name": "completed_json", "type": "string", "description": "JSON array of completed step ids/indices (save).", "required": False},
        {"name": "cards_json", "type": "string", "description": "Optional JSON object of named cards to persist with the run (save).", "required": False},
        {"name": "agent_id", "type": "string", "description": "State owner (trusted harness id injected by the runner).", "required": False, "default": ""},
        {"name": "runs_state", "type": "string", "description": "Optional JSON state seed; when given, overrides tab state (human transplant).", "required": False},
        {"name": "max_runs", "type": "integer", "description": "Max named runs retained (1-30).", "required": False, "default": 12},
        {"name": "max_steps", "type": "integer", "description": "Max steps per run (1-100).", "required": False, "default": 60},
        {"name": "max_chars", "type": "integer", "description": "Per step/label char cap (max 1000).", "required": False, "default": 300},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op applied (a done/empty run is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "run_id", "type": "string", "description": "Named run affected.", "required": False},
        {"name": "runs", "type": "list", "description": "Capped [{run_id, total, done, remaining, updated_turn}] overview (list).", "required": False},
        {"name": "total_steps", "type": "integer", "description": "Steps in the current/saved run.", "required": False},
        {"name": "done_steps", "type": "integer", "description": "Steps marked completed.", "required": False},
        {"name": "remaining_steps", "type": "integer", "description": "Steps not yet completed (0 = done).", "required": False},
        {"name": "completed", "type": "list", "description": "Capped completed step ids.", "required": False},
        {"name": "next_step", "type": "string", "description": "First uncompleted step sketch ({app_id, params}) or empty when done.", "required": False},
        {"name": "resume_hint", "type": "string", "description": "Ready-to-paste open_app params for next_step, or a done note.", "required": False},
        {"name": "cards", "type": "string", "description": "Persisted cards_json for the run (get/resume).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when runs/steps/cards were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on malformed JSON, unknown run or invalid op.", "required": False},
    ],
    "config_schema": [
        {"name": "max_runs", "type": "integer", "label": "Max Runs", "description": "Maximum named runs retained (1-30).", "required": False, "default": 12},
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Maximum steps per run (1-100).", "required": False, "default": 60},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per step/label char cap (max 1000).", "required": False, "default": 300},
    ],
}
