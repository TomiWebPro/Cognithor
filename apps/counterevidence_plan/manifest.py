MANIFEST = {
    "app_id": "counterevidence_plan",
    "name": "Counterevidence Plan",
    "description": (
        "Offline disconfirmation planner for the research loop: from capped leading "
        "claims plus an optional goal/tried/as_of, apply fixed disconfirmation "
        "strategies (negate_quantifier, reverse_relation, limitation_search, "
        "counterexample_search, retraction_search, alternative_cause, "
        "scope_challenge), dedupe against tried queries, and emit ranked challenge "
        "queries + a confirmation-bias flag and ready-to-paste web_search / "
        "query_planner params. Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "⚖️",
    "parameters": [
        {"name": "op", "type": "string", "description": "plan|clear (default plan).", "required": False, "default": "plan", "enum": ["plan", "clear"]},
        {"name": "claims", "type": "list", "description": "JSON string or list of {id/text, verdict?, confidence?, evidence:[{text,source,stance}], scope?, as_of?} leading claims.", "required": False},
        {"name": "goal", "type": "string", "description": "Optional research goal; its tokens seed limitation/counterexample query cues.", "required": False},
        {"name": "tried", "type": "list", "description": "Already-tried queries to suppress (e.g. query_planner ledger).", "required": False},
        {"name": "as_of", "type": "string", "description": "Optional year/date for scope_challenge (e.g. '2026').", "required": False},
        {"name": "strategies", "type": "list", "description": "Subset of the fixed strategy order to apply (default all).", "required": False},
        {"name": "min_confidence", "type": "integer", "description": "Confidence at/above which a claim with no contradicting evidence sets bias_flag (0-100, default 60).", "required": False, "default": 60},
        {"name": "max_claims", "type": "integer", "description": "Max claims processed (1-30, default 15).", "required": False, "default": 15},
        {"name": "max_rows", "type": "integer", "description": "Max challenge rows emitted (1-60, default 30).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "description": "Per query/reason char cap (1-300, default 200).", "required": False, "default": 200},
        {"name": "plan_state", "type": "string", "description": "Capped JSON seed/transplant of this app's own tab state; wins over tab state when supplied.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent whose tabs may be read for a live seed (injected by the harness).", "required": False},
        {"name": "tab_label", "type": "string", "description": "Open tab label for the optional live seed path.", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when at least one claim was processed and a report was emitted.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "input_count", "type": "integer", "description": "Claims processed.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{source_claim,query,strategy,reason}] rows, unique and de-duplicated.", "required": False},
        {"name": "counts", "type": "object", "description": "Number of challenge queries generated per strategy.", "required": False},
        {"name": "challenges", "type": "list", "description": "Capped claim ids/texts that produced at least one disconfirmation angle.", "required": False},
        {"name": "unassailable", "type": "list", "description": "Capped {claim,reason} rows with no safe disconfirmation angle found.", "required": False},
        {"name": "bias_flag", "type": "boolean", "description": "True when a claim at/above min_confidence has zero contradicting/against evidence.", "required": True},
        {"name": "search_params", "type": "string", "description": "Capped ready-to-paste web_search params for the top challenge query.", "required": False},
        {"name": "planner_params", "type": "string", "description": "Capped ready-to-paste query_planner.add_query params carrying the challenge queries as pending.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when claims/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty/malformed claims, bad op/caps/strategies/min_confidence.", "required": False},
    ],
    "config_schema": [
        {"name": "max_claims", "type": "integer", "label": "Max Claims", "description": "Max leading claims processed (1-30).", "required": False, "default": 15},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Max challenge rows emitted (1-60).", "required": False, "default": 30},
        {"name": "min_confidence", "type": "integer", "label": "Min Confidence", "description": "Bias-flag confidence threshold (0-100).", "required": False, "default": 60},
    ],
}
