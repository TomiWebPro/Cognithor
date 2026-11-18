MANIFEST = {
    "app_id": "step_memo",
    "name": "Step Memo",
    "description": (
        "Per-agent tab-state memoization ledger for composed runs: store a "
        "capped result-field snapshot keyed by (app_id, canonicalized params), "
        "get/reuse hits as ready-to-paste handoff_card values, track hit/miss "
        "counts. Never runs apps; offline, stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🗂️",
    "parameters": [
        {"name": "op", "type": "string", "description": "put|get|reuse|list|clear (default get).", "required": False, "default": "get", "enum": ["put", "get", "reuse", "list", "clear"]},
        {"name": "app_id", "type": "string", "description": "Target app id for put/get/reuse (part of the memo key).", "required": False},
        {"name": "params", "type": "dict", "description": "Params dict to canonicalize into the key (a JSON string is also accepted).", "required": False},
        {"name": "result", "type": "dict", "description": "For put: {field: value} result snapshot to memoize (JSON string also accepted).", "required": False},
        {"name": "fields", "type": "list", "description": "Optional subset of result field names to store (put); default all.", "required": False},
        {"name": "tab_ref", "type": "string", "description": "Optional source tab label recorded with the entry (put).", "required": False, "default": ""},
        {"name": "agent_id", "type": "string", "description": "State owner (trusted harness id injected by the runner).", "required": False, "default": ""},
        {"name": "turn", "type": "integer", "description": "Optional agent turn number for last_turn (injected; data only).", "required": False, "default": 0},
        {"name": "state_seed", "type": "string", "description": "Optional JSON state seed; when given, overrides tab state (human transplant).", "required": False},
        {"name": "max_entries", "type": "integer", "description": "Max memo entries retained (1-100).", "required": False, "default": 40},
        {"name": "max_fields", "type": "integer", "description": "Max result fields per entry (1-40).", "required": False, "default": 16},
        {"name": "max_chars", "type": "integer", "description": "Per key/value char cap (max 2000).", "required": False, "default": 400},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied (a miss is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "key", "type": "string", "description": "Short canonical key (hash prefix) for the app_id+params pair.", "required": False},
        {"name": "hit", "type": "boolean", "description": "True when get/reuse found an entry for the key.", "required": False},
        {"name": "entry", "type": "dict", "description": "Capped {app_id, params, fields, tab_ref, hits, last_turn} for the key (get/reuse/put).", "required": False},
        {"name": "values", "type": "dict", "description": "Capped {field: value} result snapshot on a hit.", "required": False},
        {"name": "reuse_hint", "type": "string", "description": "Ready-to-paste handoff_card.capture params sketch carrying the memoized fields (reuse).", "required": False},
        {"name": "entries", "type": "list", "description": "Capped [{key, app_id, hits, last_turn}] overview (list).", "required": False},
        {"name": "hit_count", "type": "integer", "description": "Total hits recorded across retained entries.", "required": False},
        {"name": "miss_count", "type": "integer", "description": "Total misses observed this session.", "required": False},
        {"name": "report", "type": "string", "description": "Compact tab-readable memo state: entries, hits, misses, top reused keys.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when entries/fields/values/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on invalid op, missing app_id/params/result, bad caps or malformed JSON.", "required": False},
    ],
    "config_schema": [
        {"name": "max_entries", "type": "integer", "label": "Max Entries", "description": "Maximum memo entries retained (1-100).", "required": False, "default": 40},
        {"name": "max_fields", "type": "integer", "label": "Max Fields", "description": "Maximum result fields per entry (1-40).", "required": False, "default": 16},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per key/value char cap (max 2000).", "required": False, "default": 400},
    ],
}
