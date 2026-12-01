MANIFEST = {
    "app_id": "source_diversity",
    "name": "Source Diversity",
    "description": (
        "Read-only evidence-base diversity audit for the research loop: derive "
        "domain/outlet/year/type/country dimensions from a capped source list, "
        "flag concentration, report balanced + imbalance, list gaps and emit "
        "ready-to-paste query_planner params to fill them. Offline, stdlib, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🌐",
    "parameters": [
        {"name": "op", "type": "string", "description": "audit|clear (default audit).", "required": False, "default": "audit", "enum": ["audit", "clear"]},
        {"name": "sources_json", "type": "string", "description": "JSON list of source objects {id, url, title?, date?, type?, outlet?, country?}. Primary input.", "required": False},
        {"name": "query", "type": "string", "description": "Research goal text stamped into each gap-filling query.", "required": False, "default": ""},
        {"name": "concentration_threshold", "type": "string", "description": "Flag a dimension when its top-value share >= this (0-1, default 0.5). String: validated/clamped in handler.", "required": False, "default": "0.5"},
        {"name": "max_sources", "type": "integer", "description": "Max source objects consumed (1-100).", "required": False, "default": 40},
        {"name": "max_field_chars", "type": "integer", "description": "Per derived-value/flag char cap (1-200).", "required": False, "default": 80},
        {"name": "max_gaps", "type": "integer", "description": "Max gap rows emitted (1-20).", "required": False, "default": 8},
        {"name": "max_chars", "type": "integer", "description": "Per query/reason char cap (max 1000).", "required": False, "default": 300},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when an audit completed (a skewed base is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "source_count", "type": "integer", "description": "Source objects consumed.", "required": False},
        {"name": "valid_count", "type": "integer", "description": "Sources with a parseable http(s) URL.", "required": False},
        {"name": "dimensions", "type": "dict", "description": "Per dimension {distinct, top, top_share, present} summary.", "required": False},
        {"name": "top_shares", "type": "dict", "description": "Dimension -> top-value share (0-1).", "required": False},
        {"name": "flags", "type": "list", "description": "Capped [{dimension, value, share, reason, severity}] concentration findings, high first.", "required": False},
        {"name": "flag_count", "type": "integer", "description": "Number of flags retained.", "required": False},
        {"name": "balanced", "type": "boolean", "description": "True when no flag fired.", "required": False},
        {"name": "imbalance", "type": "string", "description": "low|medium|high from the largest top-value share.", "required": False},
        {"name": "metadata_missing", "type": "dict", "description": "Field -> count of sources missing it (date/outlet/type/country).", "required": False},
        {"name": "gaps", "type": "list", "description": "Capped [{dimension, reason, query, hints}] rows.", "required": False},
        {"name": "gap_queries", "type": "list", "description": "Capped ready-to-paste query_planner add_query params objects.", "required": False},
        {"name": "planner_params", "type": "dict", "description": "Top gap as a ready-to-paste query_planner add_query params object.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when sources/fields/gaps were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty/malformed sources_json, bad threshold or no valid URLs.", "required": False},
    ],
    "config_schema": [
        {"name": "max_sources", "type": "integer", "label": "Max Sources", "description": "Maximum source objects consumed (1-100).", "required": False, "default": 40},
        {"name": "max_field_chars", "type": "integer", "label": "Max Field Chars", "description": "Per derived-value/flag char cap (max 200).", "required": False, "default": 80},
        {"name": "concentration_threshold", "type": "string", "label": "Concentration Threshold", "description": "Top-value share that fires a flag (0-1, default 0.5).", "required": False, "default": "0.5"},
        {"name": "max_gaps", "type": "integer", "label": "Max Gaps", "description": "Maximum gap rows emitted (1-20).", "required": False, "default": 8},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per gap-query/Next-line char cap (1-1000).", "required": False, "default": 300},
    ],
}
