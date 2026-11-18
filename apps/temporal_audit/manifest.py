MANIFEST = {
    "app_id": "temporal_audit",
    "name": "Temporal Audit",
    "description": (
        "Read-only temporal-validity gate for research claims: detect fixed "
        "temporal cue phrases in prose claims, compare each cited source date "
        "to an explicit as-of date and max_age_days, classify cued claims as "
        "fresh/stale/undated/conflicting, and emit capped rows, counts, a dirty "
        "flag and a ready-to-paste query_planner refresh sketch. No fetch, no "
        "rewrite, no truth judgement, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🕰️",
    "parameters": [
        {"name": "op", "type": "string", "description": "audit|set_sources|set_claims|clear (default audit).", "required": False, "default": "audit", "enum": ["audit", "set_sources", "set_claims", "clear"]},
        {"name": "sources", "type": "list", "description": "For set_sources or inline audit: [{id, published?, retrieved?, url?}] in source_notebook shape. A JSON string is also accepted.", "required": False},
        {"name": "claims", "type": "list", "description": "For set_claims or inline audit: [{text, sources:[id], as_of?}] from claim_extract/answer_draft. A JSON string is also accepted.", "required": False},
        {"name": "question_as_of", "type": "string", "description": "Reference date YYYY|YYYY-MM|YYYY-MM-DD for the question. Empty = derive from the latest source date; no source dates = compare claims to each other only.", "required": False, "default": ""},
        {"name": "max_age_days", "type": "integer", "description": "A cued claim whose cited sources are all older than this is stale (1-3650).", "required": False, "default": 365},
        {"name": "max_claims", "type": "integer", "description": "Max claims consumed (1-50).", "required": False, "default": 20},
        {"name": "max_sources", "type": "integer", "description": "Max sources consumed (1-100).", "required": False, "default": 40},
        {"name": "max_rows", "type": "integer", "description": "Max row outputs (1-50).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per text/query/sketch char cap (1-1000).", "required": False, "default": 300},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when sources+claims parsed and an audit ran (a dirty result is valid).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "as_of", "type": "string", "description": "Normalized as-of date actually used, or empty when derived to none.", "required": False},
        {"name": "dirty", "type": "boolean", "description": "True when any cued claim is stale/undated/conflicting.", "required": True},
        {"name": "claim_count", "type": "integer", "description": "Claims audited.", "required": False},
        {"name": "cued_count", "type": "integer", "description": "Claims with at least one temporal cue.", "required": False},
        {"name": "fresh_count", "type": "integer", "description": "Cued claims fully within the freshness window.", "required": False},
        {"name": "stale_count", "type": "integer", "description": "Cued claims whose cited sources are all too old.", "required": False},
        {"name": "undated_count", "type": "integer", "description": "Cued claims with no dated cited source.", "required": False},
        {"name": "conflicting_count", "type": "integer", "description": "Cued claims with mutually inconsistent or future-dated sources.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{claim_index, text, cue, source_dates, verdict, reason}] rows.", "required": False},
        {"name": "refresh_params", "type": "string", "description": "Capped ready-to-paste query_planner add_query sketch for stale/undated claims, else empty.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when sources/claims/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty/malformed lists, invalid date or invalid op.", "required": False},
    ],
    "config_schema": [
        {"name": "max_age_days", "type": "integer", "label": "Max Age Days", "description": "Freshness window for cued claims (1-3650).", "required": False, "default": 365},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum row outputs (1-50).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per text/query char cap (1-1000).", "required": False, "default": 300},
    ],
}
