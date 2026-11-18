MANIFEST = {
    "app_id": "evidence_saturation",
    "name": "Evidence Saturation",
    "description": (
        "Research-loop diminishing-returns detector: from an ordered sequence of "
        "search/result batches, count novel vs repeat source/claim ids, compute a "
        "marginal-yield trend and a saturated flag, and emit a ready-to-paste stop "
        "or pivot handoff. Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📉",
    "parameters": [
        {"name": "op", "type": "string", "description": "record|analyze|list|clear (default analyze). record appends one batch to tab state; analyze scores supplied batches_json or the recorded state.", "required": False, "default": "analyze", "enum": ["record", "analyze", "list", "clear"]},
        {"name": "batches_json", "type": "string", "description": "JSON list of ordered batches (oldest first): {query, sources:[ids], claims:[ids], query_id?}. Primary analyze input.", "required": False, "default": "[]"},
        {"name": "query", "type": "string", "description": "Query text for op=record (one batch).", "required": False},
        {"name": "sources_json", "type": "string", "description": "JSON list of source ids yielded by this batch for op=record.", "required": False, "default": "[]"},
        {"name": "claims_json", "type": "string", "description": "JSON list of claim ids yielded by this batch for op=record.", "required": False, "default": "[]"},
        {"name": "min_novel", "type": "integer", "description": "A batch is productive when novel_sources or novel_claims >= this (0-10, default 1).", "required": False, "default": 1},
        {"name": "window", "type": "integer", "description": "Trailing batches used for the saturation/trend decision (2-8, default 3).", "required": False, "default": 3},
        {"name": "max_batches", "type": "integer", "description": "Max batches kept/analyzed (1-30, default 20).", "required": False, "default": 20},
        {"name": "max_rows", "type": "integer", "description": "Max per-batch rows emitted (1-30, default 20).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per query/reason/hint char cap (1-500, default 240).", "required": False, "default": 240},
        {"name": "saturation_state", "type": "string", "description": "Capped JSON seed/transplant of this app's own tab state; wins over tab state when supplied.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent whose tabs may be read for an optional live seed (injected by the harness).", "required": False},
        {"name": "tab_label", "type": "string", "description": "Open tab label for the optional live seed path.", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op completed (saturated is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "batch_count", "type": "integer", "description": "Batches analyzed.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{index, query, novel_sources, novel_claims, repeat_sources, repeat_claims, productive, reason}] rows.", "required": False},
        {"name": "yield_curve", "type": "list", "description": "Capped per-batch novel-source counts (discovery curve).", "required": False},
        {"name": "novel_total", "type": "integer", "description": "First-time source+claim ids across all batches.", "required": False},
        {"name": "repeat_total", "type": "integer", "description": "Already-seen source+claim ids across all batches.", "required": False},
        {"name": "trend", "type": "string", "description": "rising|flat|declining based on first-half vs second-half novel counts.", "required": False},
        {"name": "saturated", "type": "boolean", "description": "True when the trailing window batches are all unproductive.", "required": True},
        {"name": "first_saturated_batch", "type": "integer", "description": "1-based index where the saturated streak begins, or null.", "required": False},
        {"name": "counts", "type": "object", "description": "{productive, unproductive, sources, claims} counts.", "required": False},
        {"name": "next_action", "type": "string", "description": "Ready-to-paste query_planner.next/web_search params when not saturated; evidence_sufficiency.assess + answer_seed.init stop handoff and a query_reformer pivot hint when saturated.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when batches/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty/malformed batches, bad op or bad caps.", "required": False},
    ],
    "config_schema": [
        {"name": "min_novel", "type": "integer", "label": "Min Novel", "description": "Novel ids per batch to count as productive (0-10).", "required": False, "default": 1},
        {"name": "window", "type": "integer", "label": "Window", "description": "Trailing batches for saturation/trend (2-8).", "required": False, "default": 3},
        {"name": "max_batches", "type": "integer", "label": "Max Batches", "description": "Max batches kept/analyzed (1-30).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per text/hint char cap (1-500).", "required": False, "default": 240},
    ],
}
