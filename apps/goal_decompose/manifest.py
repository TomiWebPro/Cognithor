MANIFEST = {
    "app_id": "goal_decompose",
    "name": "Goal Decompose",
    "description": (
        "Compose-loop goal-to-criteria compiler: decompose a free-text goal into "
        "ordered sub-goals and measurable acceptance criteria in goal_gate check "
        "vocabulary, flag unmeasurable sub-goals, and emit ready-to-paste "
        "goal_gate.set and task_board.add params. Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "dept/mem",
    "icon": "🧭",
    "parameters": [
        {"name": "op", "type": "string", "description": "decompose|list|clear (default decompose).", "required": False, "default": "decompose", "enum": ["decompose", "list", "clear"]},
        {"name": "name", "type": "string", "description": "Decomposition name for decompose/list; default 'default'.", "required": False, "default": "default"},
        {"name": "goal", "type": "string", "description": "Free-text compose goal for op=decompose (<=1200 chars).", "required": False, "default": ""},
        {"name": "context_json", "type": "string", "description": "Optional {subgoals?, scope?, constraints?} refinement map.", "required": False, "default": "{}"},
        {"name": "criteria_style", "type": "string", "description": "auto|strict|loose handling of unmeasurable criteria (default auto).", "required": False, "default": "auto", "enum": ["auto", "strict", "loose"]},
        {"name": "max_subgoals", "type": "integer", "description": "Max sub-goals emitted (1-12, default 6).", "required": False, "default": 6},
        {"name": "max_criteria", "type": "integer", "description": "Max criteria emitted (1-40, default 20).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per text/rationale/hint char cap (1-500, default 240).", "required": False, "default": 240},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the goal was decomposed (unmeasurable gaps are a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Decomposition name used/affected.", "required": False},
        {"name": "subgoals", "type": "list", "description": "Capped [{id,text,depends_on?,intent}] rows in goal order.", "required": False},
        {"name": "criteria", "type": "list", "description": "Capped [{id,subgoal,label,check,rationale,measurable}] rows in goal_gate.check shape.", "required": False},
        {"name": "goal_set_params", "type": "string", "description": "Ready-to-paste goal_gate.set params JSON.", "required": False},
        {"name": "task_add_params", "type": "string", "description": "One ready-to-paste task_board.add params JSON per line.", "required": False},
        {"name": "ready", "type": "boolean", "description": "True when criteria exist, all measurable, and every sub-goal has one.", "required": True},
        {"name": "gaps", "type": "list", "description": "Capped [{subgoal,reason,hint}] rows for unmeasurable sub-goals.", "required": False},
        {"name": "counts", "type": "object", "description": "{subgoals,criteria,measurable,unmeasurable}.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when goal/sub-goals/criteria/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty goal, malformed context_json, bad op/style/caps.", "required": False},
    ],
    "config_schema": [
        {"name": "criteria_style", "type": "string", "label": "Criteria Style", "description": "auto|strict|loose handling of unmeasurable criteria.", "required": False, "default": "auto"},
        {"name": "max_subgoals", "type": "integer", "label": "Max Sub-goals", "description": "Max sub-goals emitted (1-12).", "required": False, "default": 6},
        {"name": "max_criteria", "type": "integer", "label": "Max Criteria", "description": "Max criteria emitted (1-40).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per text/rationale char cap (1-500).", "required": False, "default": 240},
    ],
    "timeout_seconds": 10,
}
