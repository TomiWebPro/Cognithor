MANIFEST = {
    "app_id": "fetch_queue",
    "name": "Fetch Queue",
    "description": (
        "Deterministic offline budgeted fetch planner for the research loop: "
        "canonicalize/dedupe ranked source candidates, skip already-visited "
        "URLs, allocate a capped fetch budget across sub-questions by a declared "
        "strategy, emit an ordered fetch_url params batch with skip reasons and "
        "coverage, plus a stop hint when no useful candidate remains. Stdlib, "
        "tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📥",
    "parameters": [
        {"name": "op", "type": "string", "description": "plan|record|list|clear (default plan). plan builds a batch from supplied data; record marks a batch's URLs as visited.", "required": False, "default": "plan", "enum": ["plan", "record", "list", "clear"]},
        {"name": "candidates_json", "type": "string", "description": "JSON list of {id,url,title?,snippet?,score?,reason?,query?,subquestion_id?,type?} (source_rank/relevance_score/search_pool shape).", "required": False, "default": "[]"},
        {"name": "visited_json", "type": "string", "description": "JSON list of already-fetched URLs (strings) or {url,...} rows (source_notebook shape). Merged into the visited registry for this op.", "required": False, "default": "[]"},
        {"name": "questions_json", "type": "string", "description": "JSON list of {id,text,weight?} sub-questions (question_intake/evidence_sufficiency shape).", "required": False, "default": "[]"},
        {"name": "budget", "type": "integer", "description": "Max fetches in this batch (1-20, default 5).", "required": False, "default": 5},
        {"name": "strategy", "type": "string", "description": "coverage|score|round_robin (default coverage). coverage spreads slots across sub-questions by weight then score; score takes top-N by score; round_robin rotates by originating query.", "required": False, "default": "coverage", "enum": ["coverage", "score", "round_robin"]},
        {"name": "min_score", "type": "string", "description": "Drop candidates whose supplied score is below this floor (0-100, default 0). Candidates with no score are kept.", "required": False, "default": "0"},
        {"name": "batch", "type": "string", "description": "For record: JSON list of URLs (or queue rows) fetched this batch; stored in the visited registry.", "required": False},
        {"name": "state_json", "type": "string", "description": "Capped JSON seed/transplant of the visited registry {urls,count}; wins over tab state when supplied.", "required": False},
        {"name": "max_rows", "type": "integer", "description": "Max rows per output list (1-50, default 20).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per title/reason/why/url char cap (1-500, default 200).", "required": False, "default": 200},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op ran (an empty queue / uncovered question is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "budget", "type": "integer", "description": "Fetch budget for this plan.", "required": False},
        {"name": "strategy", "type": "string", "description": "Allocation strategy applied.", "required": False},
        {"name": "candidate_count", "type": "integer", "description": "Candidates consumed after parsing.", "required": False},
        {"name": "planned_count", "type": "integer", "description": "Fetches placed in the queue (<= budget).", "required": False},
        {"name": "skipped_count", "type": "integer", "description": "Candidates skipped (visited/duplicate/low_score/no_subquestion).", "required": False},
        {"name": "exhausted", "type": "boolean", "description": "True when planned_count == budget (full batch).", "required": False},
        {"name": "queue", "type": "list", "description": "Capped [{id,url,title,score,reason,subquestion_id,why}] rows in fetch order.", "required": False},
        {"name": "fetch_params_json", "type": "string", "description": "Ready-to-paste JSON list of fetch_url params (one per queued row), in order.", "required": False},
        {"name": "skipped", "type": "list", "description": "Capped [{id,url,reason}] rows explaining each skip.", "required": False},
        {"name": "coverage", "type": "list", "description": "Capped [{subquestion_id,text,planned,visited,uncovered}] rows.", "required": False},
        {"name": "uncovered_ids", "type": "list", "description": "Capped ids of sub-questions with no queued and no visited source.", "required": False},
        {"name": "stop_hint", "type": "string", "description": "Ready-to-paste evidence_saturation / evidence_sufficiency / query_planner params when no useful candidate remains (or when a sub-question is uncovered).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when candidates/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, empty candidates (for plan), bad budget/min_score/strategy or unknown op.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the planner (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Full capped JSON visited registry; pass back via state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "budget", "type": "integer", "label": "Fetch Budget", "description": "Max fetches per batch (1-20).", "required": False, "default": 5},
        {"name": "strategy", "type": "string", "label": "Strategy", "description": "coverage|score|round_robin.", "required": False, "default": "coverage"},
        {"name": "min_score", "type": "string", "label": "Min Score", "description": "Drop supplied scores below this floor (0-100).", "required": False, "default": "0"},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum rows per output list (1-50).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per text/reason/hint char cap (1-500).", "required": False, "default": 200},
    ],
}
