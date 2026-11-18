MANIFEST = {
    "app_id": "query_reformer",
    "name": "Query Reformer",
    "description": (
        "Offline dead-end query reformulation adapter for the research loop: from "
        "capped dead-end queries plus an optional goal/terms/as_of and a small "
        "synonyms map, apply fixed rewrite strategies (add_term, drop_term, "
        "quote_phrase, site_hint, add_year, synonym), dedupe against already-tried "
        "queries, and emit ranked reformulations, strategy counts, an "
        "unrecoverable list and ready-to-paste query_planner / web_search params. "
        "Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔁",
    "parameters": [
        {"name": "op", "type": "string", "description": "reformulate|clear (default reformulate).", "required": False, "default": "reformulate", "enum": ["reformulate", "clear"]},
        {"name": "deadends", "type": "list", "description": "JSON string or list of {query, reason?, yield?, query_id?} dead-end queries.", "required": False},
        {"name": "goal", "type": "string", "description": "Optional research goal; its tokens feed add_term / site_hint rewrites.", "required": False},
        {"name": "terms", "type": "list", "description": "Optional extra term bank for add_term (e.g. uncovered sub-question keywords).", "required": False},
        {"name": "as_of", "type": "string", "description": "Optional year/date string for add_year (e.g. '2026').", "required": False},
        {"name": "synonyms", "type": "object", "description": "Optional {term: [synonym, ...]} overrides layered on the tiny built-in table.", "required": False},
        {"name": "exclude", "type": "list", "description": "Already-tried queries to suppress (dedupe), from query_planner's ledger.", "required": False},
        {"name": "strategies", "type": "list", "description": "Subset of the fixed strategy order to apply (default all).", "required": False},
        {"name": "max_queries", "type": "integer", "description": "Max dead-end queries processed (1-40, default 20).", "required": False, "default": 20},
        {"name": "max_rows", "type": "integer", "description": "Max reformulation rows emitted (1-80, default 40).", "required": False, "default": 40},
        {"name": "max_chars", "type": "integer", "description": "Per query/reason char cap (1-500, default 240).", "required": False, "default": 240},
        {"name": "reform_state", "type": "string", "description": "Capped JSON seed/transplant of this app's own tab state; wins over tab state when supplied.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent whose tabs may be read for a live seed (injected by the harness).", "required": False},
        {"name": "tab_label", "type": "string", "description": "Open tab label for the optional live seed path.", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when at least one dead-end query was processed and a report was emitted.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "input_count", "type": "integer", "description": "Dead-end queries processed.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{source_query,query,strategy,reason}] rows, unique and de-duplicated.", "required": False},
        {"name": "unrecoverable", "type": "list", "description": "Capped {query,reason} rows with no safe rewrite (e.g. empty after normalization).", "required": False},
        {"name": "skipped", "type": "list", "description": "Capped rewrite queries suppressed because they were already tried (exclude/prior state).", "required": False},
        {"name": "counts", "type": "object", "description": "Number of rewrites per strategy applied.", "required": False},
        {"name": "next_query_params", "type": "string", "description": "Capped ready-to-paste web_search params for the highest-priority rewrite.", "required": False},
        {"name": "planner_params", "type": "string", "description": "Capped ready-to-paste query_planner.add_query params carrying the rewrites as pending queries.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when queries/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty/malformed deadends, bad op/caps/strategies/synonyms.", "required": False},
    ],
    "config_schema": [
        {"name": "max_queries", "type": "integer", "label": "Max Queries", "description": "Max dead-end queries processed (1-40).", "required": False, "default": 20},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Max reformulation rows emitted (1-80).", "required": False, "default": 40},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per query/reason char cap (1-500).", "required": False, "default": 240},
    ],
}
