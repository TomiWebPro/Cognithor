MANIFEST = {
    "app_id": "metric_recompute",
    "name": "Metric Recompute",
    "description": (
        "Deterministic offline numeric-claim verifier for the research loop: "
        "recompute capped statistics (count/sum/mean/median/min/max/unique_count/"
        "rate) from a supplied row-set, compare each to a claimed value under an "
        "explicit tolerance and eq/gte/lte check, emit confirmed/refuted/"
        "indeterminate verdicts with computed values and deltas, and hand "
        "corrections to metric_reconcile / claim_verdict / answer_review. Stdlib, "
        "tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧮",
    "parameters": [
        {"name": "op", "type": "string", "description": "verify|set|run|list|clear (default verify). verify scores supplied rows/claims; set stores a dataset+claims; run re-scores stored data.", "required": False, "default": "verify", "enum": ["verify", "set", "run", "list", "clear"]},
        {"name": "rows_json", "type": "string", "description": "JSON list of row objects {column:value} (csv_table/sqlite_query/data_join/data_profile shape).", "required": False, "default": "[]"},
        {"name": "claims_json", "type": "string", "description": "JSON list of claims {id,text?,metric,column?,filter?,check,value,tolerance?,relative_tol?,source?}. metric=count|sum|mean|median|min|max|unique_count|rate; check=eq|gte|lte (default eq).", "required": False, "default": "[]"},
        {"name": "dataset", "type": "string", "description": "For set: JSON {rows:[...], claims:[...]} stored in tab state. A JSON string is also accepted.", "required": False},
        {"name": "name", "type": "string", "description": "Dataset name for set/run/list/clear (empty = current).", "required": False, "default": ""},
        {"name": "state_json", "type": "string", "description": "Capped JSON seed/transplant of the dataset registry {datasets,current}; wins over tab state when supplied.", "required": False},
        {"name": "tolerance", "type": "string", "description": "Default absolute tolerance when a claim omits it (0-1e9, default 0); value==0 uses 1e-9.", "required": False, "default": "0"},
        {"name": "max_rows", "type": "integer", "description": "Max rows consumed (1-200, default 60).", "required": False, "default": 60},
        {"name": "max_claims", "type": "integer", "description": "Max claims consumed (1-40, default 20).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per text/reason/hint char cap (1-500, default 200).", "required": False, "default": 200},
        {"name": "agent_id", "type": "string", "description": "Agent whose tabs may be read for an optional live seed (injected by the harness).", "required": False},
        {"name": "tab_label", "type": "string", "description": "Open tab label for the optional live seed path.", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op ran (a refuted/indeterminate finding is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "dataset_name", "type": "string", "description": "Dataset scored (or empty for inline verify).", "required": False},
        {"name": "row_count", "type": "integer", "description": "Rows consumed.", "required": False},
        {"name": "claim_count", "type": "integer", "description": "Claims evaluated.", "required": False},
        {"name": "confirmed", "type": "integer", "description": "Claims whose claimed value matched the recomputed value.", "required": False},
        {"name": "refuted", "type": "integer", "description": "Claims whose claimed value contradicted the recomputed value.", "required": False},
        {"name": "indeterminate", "type": "integer", "description": "Claims that could not be recomputed (missing column/non-numeric/empty filter).", "required": False},
        {"name": "clean", "type": "boolean", "description": "True when every claim was confirmed.", "required": True},
        {"name": "rows", "type": "list", "description": "Capped [{id,text,metric,computed,claimed,delta,check,verdict,reason,source}] rows, one per claim.", "required": False},
        {"name": "discrepancy_ids", "type": "list", "description": "Capped ids of refuted claims.", "required": False},
        {"name": "indeterminate_ids", "type": "list", "description": "Capped ids of claims that could not be recomputed.", "required": False},
        {"name": "reconcile_json", "type": "string", "description": "Ready-to-paste metric_reconcile observations_json of {id: computed} values.", "required": False},
        {"name": "verdict_json", "type": "string", "description": "Ready-to-paste claim_verdict evidence rows: supports for confirmed, contradicts for refuted, neutral for indeterminate.", "required": False},
        {"name": "review_hint", "type": "string", "description": "Ready-to-paste answer_review params flagging refuted numeric claims in the current draft.", "required": False},
        {"name": "search_hint", "type": "string", "description": "Ready-to-paste fetch_url / web_search params to re-source rows for indeterminate claims.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when rows/claims/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, empty rows/claims, bad metric/check/tolerance/caps or unknown op.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the verifier (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Full capped JSON dataset registry; pass back via state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "tolerance", "type": "string", "label": "Default Tolerance", "description": "Default absolute tolerance when a claim omits one (0-1e9).", "required": False, "default": "0"},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum rows consumed (1-200).", "required": False, "default": 60},
        {"name": "max_claims", "type": "integer", "label": "Max Claims", "description": "Maximum claims consumed (1-40).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per text/reason/hint char cap (1-500).", "required": False, "default": 200},
    ],
}
