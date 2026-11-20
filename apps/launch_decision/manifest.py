MANIFEST = {
    "app_id": "launch_decision",
    "name": "Launch Decision",
    "description": (
        "Unified pre-launch decision for composed runs. One mode param selects "
        "outcome (score acceptance criteria against captured snapshots), score "
        "(normalize dev-gate flags to a blocking list) or join (fold upstream "
        "lens reports into one go|conditional|no-go with owning rows). Absorbs "
        "the queued launch_gate as join mode. Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🚦",
    "parameters": [
        {"name": "mode", "type": "string", "description": "Decision lens: outcome|score|join (required).", "required": True, "default": "outcome", "enum": ["outcome", "score", "join"]},
        {"name": "op", "type": "string", "description": "Operation: run|list|clear (default run; list is outcome-only).", "required": False, "default": "run", "enum": ["run", "list", "clear"]},
        {"name": "state_json", "type": "string", "description": "Capped JSON tab-state seed/transplant; wins over stored tab state when supplied.", "required": False, "default": ""},
        {"name": "max_rows", "type": "integer", "description": "Max rows/owners emitted (1-50).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per value/hint/reason char cap (1-1000).", "required": False, "default": 300},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the decision (runner-injected).", "required": False, "default": ""},
        {"name": "goal_json", "type": "string", "description": "outcome: JSON {id?,text,criteria,observations?,context?}; consolidates goal+observations.", "required": False, "default": "{}"},
        {"name": "on_unmet", "type": "string", "description": "outcome: next action when not done — replan|resume|refine_question|report.", "required": False, "default": "replan", "enum": ["replan", "resume", "refine_question", "report"]},
        {"name": "results_json", "type": "string", "description": "score: JSON gate-name->result map, or {results,gates,required,flag_overrides,diff_stats}.", "required": False, "default": "{}"},
        {"name": "reports_json", "type": "string", "description": "join: JSON report-name->verdict map, or {reports,required}.", "required": False, "default": "{}"},
        {"name": "strict", "type": "boolean", "description": "join: a missing required report blocks (never a silent pass).", "required": False, "default": True},
        {"name": "allow_conditional", "type": "boolean", "description": "join: warnings yield conditional (else no-go).", "required": False, "default": True},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the operation ran (a red verdict is a valid finding).", "required": True},
        {"name": "mode", "type": "string", "description": "Mode applied.", "required": False},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "done", "type": "boolean", "description": "outcome: every criterion met.", "required": False},
        {"name": "ready", "type": "boolean", "description": "score: no blocking gate.", "required": False},
        {"name": "verdict", "type": "string", "description": "join: go|conditional|no-go.", "required": False},
        {"name": "score", "type": "string", "description": "Capped '<met>/<count>' or '<pass>/<scored>' scoreboard.", "required": False},
        {"name": "counts", "type": "object", "description": "Counts of normalized rows/verdicts.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped compact row list, one per criterion/gate/report.", "required": False},
        {"name": "unmet", "type": "list", "description": "outcome: unmet/unknown criterion ids.", "required": False},
        {"name": "blocking", "type": "list", "description": "Blocking rows naming the owning gate/report/step.", "required": False},
        {"name": "warnings", "type": "list", "description": "Warning rows naming the owning report.", "required": False},
        {"name": "missing", "type": "list", "description": "Missing required report names (strict join).", "required": False},
        {"name": "next_hint", "type": "string", "description": "Ready-to-paste next action for the current verdict.", "required": False},
        {"name": "workflow_hint", "type": "string", "description": "Ready-to-paste workflow fan-out hint (join, go only).", "required": False},
        {"name": "task_hint", "type": "string", "description": "Ready-to-paste commit_message params (score).", "required": False},
        {"name": "notify_hint", "type": "string", "description": "Ready-to-paste git/notify hint (score).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when rows/chars/values were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed input, unknown mode/op or empty input.", "required": False},
        {"name": "state_json", "type": "string", "description": "Full capped JSON state; pass back as state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Max rows/owners emitted (1-50).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per value/hint/reason char cap (1-1000).", "required": False, "default": 300},
    ],
}
