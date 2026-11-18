MANIFEST = {
    "app_id": "capability_match",
    "name": "Capability Match",
    "description": (
        "Deterministic read-only goal-to-app shortlist for composing apps: "
        "score a pasted app catalog by weighted token overlap with a goal, emit "
        "a capped ranked match list, a selected shortlist, a dept-phased step "
        "skeleton, uncovered goal gaps and ready-to-paste recipe_book/plan_"
        "validate params. Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "media",
    "icon": "🧭",
    "parameters": [
        {"name": "op", "type": "string", "description": "set_catalog|match|add_app|list|clear (default match).", "required": False, "default": "match", "enum": ["set_catalog", "match", "add_app", "list", "clear"]},
        {"name": "goal", "type": "string", "description": "Free-text goal to match against the catalog (primary input for op=match).", "required": False, "default": ""},
        {"name": "catalog_json", "type": "string", "description": "JSON list of {app_id, name?, description?, dept?} descriptors for op=set_catalog / a one-shot match.", "required": False, "default": "[]"},
        {"name": "apps_text", "type": "string", "description": "Raw catalog fallback: one 'app_id - description' per line (used when catalog_json is empty).", "required": False, "default": ""},
        {"name": "add_json", "type": "string", "description": "JSON descriptor to append for op=add_app.", "required": False, "default": "{}"},
        {"name": "boost_json", "type": "string", "description": "JSON {term: weight} term boosts (default {}).", "required": False, "default": "{}"},
        {"name": "catalog_state", "type": "string", "description": "Capped JSON seed/transplant of the catalog; wins over tab state when supplied.", "required": False},
        {"name": "min_score", "type": "number", "description": "Minimum score to include a match (0-100, default 0.5).", "required": False, "default": 0.5},
        {"name": "stopwords", "type": "boolean", "description": "Drop a fixed English stopword set when tokenizing (default true).", "required": False, "default": True},
        {"name": "max_apps", "type": "integer", "description": "Max catalog apps retained (1-200, default 100).", "required": False, "default": 100},
        {"name": "max_matches", "type": "integer", "description": "Max match rows emitted (1-40, default 12).", "required": False, "default": 12},
        {"name": "max_steps", "type": "integer", "description": "Max step-skeleton rows (1-30, default 10).", "required": False, "default": 10},
        {"name": "max_chars", "type": "integer", "description": "Per reason/description char cap (1-1000, default 200).", "required": False, "default": 200},
        {"name": "timeout_seconds", "type": "integer", "description": "Soft wall-clock budget for scoring (hard cap 30).", "required": False, "default": 5},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when scoring completed or a catalog op applied (empty matches are valid).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "goal", "type": "string", "description": "Goal as resolved.", "required": False},
        {"name": "catalog_size", "type": "integer", "description": "Apps in the catalog (capped).", "required": False},
        {"name": "matches", "type": "list", "description": "Capped [{app_id, score, matched_terms, dept, reason}] rows sorted by score desc then app_id.", "required": False},
        {"name": "selected", "type": "list", "description": "Capped shortlist of app_ids at/above min_score (top matches).", "required": False},
        {"name": "steps", "type": "list", "description": "Dept-phased step skeleton [{app_id, role, params:{}}] (capped).", "required": False},
        {"name": "gaps", "type": "list", "description": "Goal terms no catalog app matched (capped); a 'no app covers X' signal.", "required": False},
        {"name": "recipe_params", "type": "dict", "description": "Ready-to-paste recipe_book params {op:'save', name:<short goal>, steps:[...], steps_json:<steps>} (empty when no matches).", "required": False},
        {"name": "validate_params", "type": "dict", "description": "Ready-to-paste plan_validate params {steps:[{app_id, params:{}}, ...]} from the skeleton.", "required": False},
        {"name": "apps", "type": "list", "description": "Capped [{app_id, dept}] rows for op=list.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when catalog/matches/steps/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, missing goal or bad min_score.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the match (runner-injected).", "required": False},
        {"name": "catalog_state", "type": "string", "description": "Full capped JSON catalog; pass it back as catalog_state for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "min_score", "type": "string", "label": "Min Score", "description": "Minimum score to include a match (0-100).", "required": False, "default": "0.5"},
        {"name": "stopwords", "type": "boolean", "label": "Use Stopwords", "description": "Drop fixed stopwords when tokenizing.", "required": False, "default": True},
        {"name": "max_matches", "type": "integer", "label": "Max Matches", "description": "Maximum match rows emitted (1-40).", "required": False, "default": 12},
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Maximum skeleton rows (1-30).", "required": False, "default": 10},
    ],
}
