MANIFEST = {
    "app_id": "question_intake",
    "name": "Question Intake",
    "description": (
        "Per-agent tab-state research-loop front gate: detect underspecification "
        "in a raw user question (vague metrics, missing scope, deictic references, "
        "multi-part intents) against fixed cue tables; emit capped ambiguity rows, "
        "clarifying questions, an assumed-scope refined goal, a part list and "
        "ready-to-paste query_planner / answer_outline params. No I/O, no network."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧭",
    "parameters": [
        {"name": "op", "type": "string", "description": "scope|clear (default scope).", "required": False, "default": "scope", "enum": ["scope", "clear"]},
        {"name": "question", "type": "string", "description": "Raw user question to scope (op=scope).", "required": False},
        {"name": "context", "type": "string", "description": "Optional one-line domain/context hint used only to sharpen cue reasons.", "required": False, "default": ""},
        {"name": "assumed_scope", "type": "object", "description": "Object or JSON string {time?,place?,population?,metric?,basis?} resolving flagged ambiguities (e.g. metric='cost', time='last 12 months').", "required": False},
        {"name": "clarify", "type": "boolean", "description": "Emit clarifying_questions (default true).", "required": False, "default": True},
        {"name": "max_chars", "type": "integer", "description": "Per question/field char cap (1-1000).", "required": False, "default": 500},
        {"name": "max_rows", "type": "integer", "description": "Max ambiguity/part/clarifying rows (1-30).", "required": False, "default": 12},
        {"name": "intake_state", "type": "string", "description": "Capped JSON seed/transplant of this app's own tab state; wins over tab state when supplied.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent whose tabs may be read for an optional live seed (injected by the harness).", "required": False},
        {"name": "tab_label", "type": "string", "description": "Open tab label for the optional live seed path.", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a question was scoped (a flagged question is a valid finding).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "question", "type": "string", "description": "Capped raw question.", "required": False},
        {"name": "ambiguities", "type": "list", "description": "Capped [{cue,kind,field,severity,reason}] rows still open after assumptions.", "required": False},
        {"name": "parts", "type": "list", "description": "Capped [{id,text}] sub-questions (one when single-intent).", "required": False},
        {"name": "clarifying_questions", "type": "list", "description": "Capped ready-to-ask questions, one per open ambiguity (op=clarify).", "required": False},
        {"name": "refined_goal", "type": "string", "description": "Capped question + explicit assumptions + [scope TBD: dim] markers for unresolved dims.", "required": False},
        {"name": "assumptions", "type": "list", "description": "Capped 'Assumed <dim>: <value>' rows supplied via assumed_scope.", "required": False},
        {"name": "uncovered", "type": "list", "description": "Scope dimensions still open after assumptions.", "required": False},
        {"name": "ready", "type": "boolean", "description": "True when no research-blocking ambiguity remains (multi-part is structural, non-blocking).", "required": True},
        {"name": "query_params", "type": "string", "description": "Capped JSON array of ready-to-paste query_planner params: set_goal on refined_goal, then add_query on the first part.", "required": False},
        {"name": "outline_params", "type": "string", "description": "Capped ready-to-paste answer_outline init params with one section per part.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when chars/rows were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty question, malformed assumed_scope JSON or invalid op.", "required": False},
    ],
    "config_schema": [
        {"name": "max_chars", "type": "integer", "label": "Max Field Chars", "description": "Per question/field char cap (1-1000).", "required": False, "default": 500},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Max ambiguity/part/clarifying rows (1-30).", "required": False, "default": 12},
        {"name": "clarify", "type": "boolean", "label": "Clarify", "description": "Emit clarifying questions.", "required": False, "default": True},
    ],
}
