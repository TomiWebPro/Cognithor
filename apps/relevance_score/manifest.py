MANIFEST = {
    "app_id": "relevance_score",
    "name": "Relevance Score",
    "description": (
        "Read-only topical-relevance scorer for research loops: score capped "
        "search/result candidates against a goal by stopword-filtered token "
        "overlap plus phrase/number/query bonuses, emit ranked rows, a top_id "
        "and a ready-to-paste fetch_url params sketch. Offline, stdlib, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🎯",
    "parameters": [
        {"name": "op", "type": "string", "description": "score|clear (default score).", "required": False, "default": "score", "enum": ["score", "clear"]},
        {"name": "goal", "type": "string", "description": "Research goal / sub-query candidates are scored against.", "required": False, "default": ""},
        {"name": "results_json", "type": "string", "description": "JSON array of candidates {id, title, snippet?, url?, query?}. Primary input.", "required": False},
        {"name": "query", "type": "string", "description": "Optional sub-query whose terms get an extra relevance bonus.", "required": False, "default": ""},
        {"name": "stopwords_extra", "type": "list", "description": "Extra stopwords to ignore when tokenizing.", "required": False, "default": []},
        {"name": "min_score", "type": "number", "description": "Candidates below this score are low-relevance (0-1, default 0.15).", "required": False, "default": 0.15},
        {"name": "max_results", "type": "integer", "description": "Max candidates consumed (1-100).", "required": False, "default": 40},
        {"name": "max_rows", "type": "integer", "description": "Max ranked rows emitted (1-100).", "required": False, "default": 40},
        {"name": "max_chars", "type": "integer", "description": "Per reason/title char cap (max 1000).", "required": False, "default": 300},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a scoring pass completed (a low-relevance result is valid).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "goal", "type": "string", "description": "Goal used for scoring.", "required": False},
        {"name": "scored_count", "type": "integer", "description": "Number of candidates scored.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{id, score, matched_terms, reason, url}] rows, score desc.", "required": False},
        {"name": "top_id", "type": "string", "description": "Id of the highest-scoring candidate.", "required": False},
        {"name": "top_score", "type": "number", "description": "Score of the top candidate.", "required": False},
        {"name": "low_count", "type": "integer", "description": "Candidates scoring below min_score.", "required": False},
        {"name": "fetch_params", "type": "string", "description": "Ready-to-paste fetch_url params sketch for the top candidate.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when results/rows/text were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty/malformed results_json, missing id or missing goal.", "required": False},
    ],
    "config_schema": [
        {"name": "min_score", "type": "string", "label": "Min Score", "description": "Low-relevance threshold (0-1).", "required": False, "default": "0.15"},
        {"name": "max_results", "type": "integer", "label": "Max Results", "description": "Maximum candidates consumed (1-100).", "required": False, "default": 40},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per reason/title char cap (max 1000).", "required": False, "default": 300},
    ],
}
