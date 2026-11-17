MANIFEST = {
    "app_id": "query_planner",
    "name": "Query Planner",
    "description": (
        "Per-agent research search plan in tab state: decompose a goal into "
        "de-duplicated sub-queries, track coverage and emit the next query as "
        "ready-to-run web_search params. No network or filesystem I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔎",
    "parameters": [
        {"name": "op", "type": "string", "description": "set_goal|add_query|mark|dedupe|next|coverage|clear (default coverage).", "required": False, "default": "coverage", "enum": ["set_goal", "add_query", "mark", "dedupe", "next", "coverage", "clear"]},
        {"name": "goal", "type": "string", "description": "Research goal text for op=set_goal.", "required": False},
        {"name": "query", "type": "string", "description": "Sub-query text for op=add_query.", "required": False},
        {"name": "hints", "type": "string", "description": "Comma-separated site:/term: hints for op=add_query.", "required": False, "default": ""},
        {"name": "index", "type": "integer", "description": "1-based query row for op=mark.", "required": False},
        {"name": "status", "type": "string", "description": "pending|answered|deadend for op=mark (default answered).", "required": False, "default": "answered", "enum": ["pending", "answered", "deadend"]},
        {"name": "queries", "type": "list", "description": "Seed [{text, hints, status}] list when opening/init.", "required": False},
        {"name": "max_queries", "type": "integer", "description": "Query cap (max 30).", "required": False, "default": 12},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "goal", "type": "string", "description": "Current research goal.", "required": False},
        {"name": "queries", "type": "list", "description": "Capped [{text, hints, status}] rows.", "required": True},
        {"name": "query_count", "type": "integer", "description": "Number of queries.", "required": True},
        {"name": "coverage", "type": "string", "description": "Compact counts: answered=N pending=N deadend=N total=N.", "required": False},
        {"name": "next_query", "type": "string", "description": "Text of the first pending query (op=next).", "required": False},
        {"name": "next_params", "type": "object", "description": "Ready-to-run web_search params sketch, e.g. {\"query\": \"...\"} (op=next).", "required": False},
        {"name": "error", "type": "string", "description": "Error on invalid op/index, empty text or duplicate query.", "required": False},
    ],
    "config_schema": [
        {"name": "max_queries", "type": "integer", "label": "Max Queries", "description": "Maximum sub-queries kept (1-30).", "required": False, "default": 12},
        {"name": "max_text_chars", "type": "integer", "label": "Max Text Chars", "description": "Per goal/query/hints text cap (max 500).", "required": False, "default": 200},
    ],
}
