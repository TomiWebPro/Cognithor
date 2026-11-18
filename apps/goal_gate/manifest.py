MANIFEST = {
    "app_id": "goal_gate",
    "name": "Goal Gate",
    "description": (
        "Per-agent tab-state final outcome verifier for composed runs: set a goal "
        "with explicit acceptance criteria (eq/ne/contains/gt/lt/exists/non_empty/"
        "count_at_least), capture named observation snapshots, eval each criterion "
        "to met/unmet/unknown with reasons, and emit counts, a done flag, a score, "
        "a compact report, unmet ids and a ready-to-paste next action. No I/O, no "
        "step execution, no mutation of other tabs."
    ),
    "version": "1.0.0",
    "author": "media",
    "icon": "🎯",
    "parameters": [
        {"name": "op", "type": "string", "description": "set|capture|eval|list|get|clear (default eval).", "required": False, "default": "eval", "enum": ["set", "capture", "eval", "list", "get", "clear"]},
        {"name": "goal", "type": "object", "description": "For set: {id?, text, criteria:[{id,label?,check:{source,field?,op,value?}}]}. A JSON string is also accepted.", "required": False},
        {"name": "observations", "type": "object", "description": "For capture or inline eval: {<source>: <result_json>} named snapshots. A JSON string is also accepted.", "required": False},
        {"name": "context", "type": "object", "description": "Optional flat {field:value} map for criteria with a bare field (no source). A JSON string is also accepted.", "required": False},
        {"name": "on_unmet", "type": "string", "description": "Next action when eval is not done: replan|resume|refine_question|report (default replan).", "required": False, "default": "replan", "enum": ["replan", "resume", "refine_question", "report"]},
        {"name": "name", "type": "string", "description": "Goal id for get/clear (empty = current goal).", "required": False, "default": ""},
        {"name": "goal_state", "type": "string", "description": "Capped JSON seed/transplant of the goal registry {goals,current}; wins over tab state when supplied.", "required": False},
        {"name": "observations_state", "type": "string", "description": "Capped JSON seed/transplant of the observation snapshots; wins over tab state when supplied.", "required": False},
        {"name": "max_criteria", "type": "integer", "description": "Max criteria consumed (1-40).", "required": False, "default": 20},
        {"name": "max_rows", "type": "integer", "description": "Max report/rows entries (1-50).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per value/hint/report char cap (1-1000).", "required": False, "default": 300},
        {"name": "timeout_seconds", "type": "integer", "description": "Soft wall-clock budget for evaluating (hard cap 30).", "required": False, "default": 5},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the operation ran (an unmet/partial eval is a valid finding).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "has_goal", "type": "boolean", "description": "True when a goal with criteria is loaded.", "required": False},
        {"name": "goal_id", "type": "string", "description": "Current goal id, or empty.", "required": False},
        {"name": "goal_text", "type": "string", "description": "Capped goal statement.", "required": False},
        {"name": "criteria_count", "type": "integer", "description": "Criteria evaluated.", "required": False},
        {"name": "met_count", "type": "integer", "description": "Criteria classified met.", "required": False},
        {"name": "unmet_count", "type": "integer", "description": "Criteria classified unmet.", "required": False},
        {"name": "unknown_count", "type": "integer", "description": "Criteria with no bound observation.", "required": False},
        {"name": "done", "type": "boolean", "description": "True only when criteria_count>0 and every criterion is met.", "required": True},
        {"name": "score", "type": "string", "description": "Capped '<met>/<count>' scoreboard string.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{id,label,status,observed,expected,reason}] rows, one per criterion.", "required": False},
        {"name": "report", "type": "string", "description": "Capped human-readable goal + per-criterion scoreboard.", "required": False},
        {"name": "unmet", "type": "list", "description": "Capped ids of unmet/unknown criteria.", "required": False},
        {"name": "next_hint", "type": "string", "description": "Ready-to-paste action chosen by on_unmet when not done, else a short 'goal met' confirmation.", "required": False},
        {"name": "goals", "type": "list", "description": "For list: capped [{id,text,criteria_count}] rows.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when criteria/rows/values/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on malformed goal/observations, empty criteria, unknown op/condition or on_unmet value.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the gate (runner-injected).", "required": False},
        {"name": "goal_state", "type": "string", "description": "Full capped JSON goal registry; pass it back as goal_state for the offline path.", "required": False},
        {"name": "observations_state", "type": "string", "description": "Full capped JSON observation snapshots; pass back for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "max_criteria", "type": "integer", "label": "Max Criteria", "description": "Max criteria consumed (1-40).", "required": False, "default": 20},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Max report/row entries (1-50).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per value/hint/report char cap (1-1000).", "required": False, "default": 300},
    ],
}
