MANIFEST = {
    "app_id": "data_profile",
    "name": "Data Profile",
    "description": (
        "Deterministic read-only data-quality profiler for composed runs: infer "
        "column types/empties/cardinality/ranges over a capped row-set, check a "
        "join key, emit capped issues with severities, a clean flag, a suggested "
        "key, cleaned rows and ready-to-paste data_join params. Stdlib, "
        "tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "media",
    "icon": "🔬",
    "parameters": [
        {
            "name": "op",
            "type": "string",
            "description": "load|profile|list|clear (default profile). profile uses rows_json when supplied, else a loaded set.",
            "required": False,
            "default": "profile",
            "enum": ["load", "profile", "list", "clear"],
        },
        {"name": "name", "type": "string", "description": "Row-set name for op=load / included in the hand-off params.", "required": False, "default": ""},
        {"name": "rows_json", "type": "string", "description": "JSON list of flat {column:value} rows to profile (primary offline path).", "required": False, "default": "[]"},
        {"name": "rows_state", "type": "string", "description": "Capped JSON seed/transplant of the named row-set registry; wins over tab state when supplied.", "required": False},
        {"name": "key", "type": "string", "description": "Column to treat as the intended join key (empty = only suggest).", "required": False, "default": ""},
        {"name": "max_empty_pct", "type": "integer", "description": "Empty percentage at/above which a column is flagged high_null (0-100).", "required": False, "default": 20},
        {"name": "max_rows", "type": "integer", "description": "Max input/cleaned rows profiled (1-200).", "required": False, "default": 100},
        {"name": "max_cols", "type": "integer", "description": "Max columns profiled (1-40).", "required": False, "default": 20},
        {"name": "max_values", "type": "integer", "description": "Max distinct/sample values counted per column (1-100).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "description": "Per value/sample/detail char cap (1-1000).", "required": False, "default": 200},
        {"name": "timeout_seconds", "type": "integer", "description": "Soft wall-clock budget for profiling (hard cap 30).", "required": False, "default": 5},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a row-set was parsed and profiled (dirty data is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Row-set name as resolved.", "required": False},
        {"name": "row_count", "type": "integer", "description": "Rows profiled (before the return cap).", "required": False},
        {"name": "column_count", "type": "integer", "description": "Columns profiled.", "required": False},
        {"name": "columns", "type": "list", "description": "Capped [{name, type, filled, empty_pct, distinct, min, max, sample}] rows.", "required": False},
        {"name": "issues", "type": "list", "description": "Capped [{severity, code, column, detail}] rows; code in empty_key|duplicate_key|mixed_type|high_null|all_empty.", "required": False},
        {"name": "issue_count", "type": "integer", "description": "Issues retained.", "required": False},
        {"name": "clean", "type": "boolean", "description": "True when no error-severity issue was found.", "required": False},
        {"name": "key_stats", "type": "dict", "description": "For the nominated key: {key, present, unique, duplicate_rows, empty}.", "required": False},
        {"name": "suggested_key", "type": "string", "description": "Column with the best present-ratio x uniqueness score (empty when none).", "required": False},
        {"name": "clean_rows", "type": "list", "description": "Capped rows with empty-key rows removed when a key was given (else the input rows).", "required": False},
        {"name": "load_params", "type": "string", "description": "Capped ready-to-paste data_join params {op:'load', name:<name>, rows:<clean_rows>}.", "required": False},
        {"name": "sets", "type": "list", "description": "Capped [{name, rows, columns}] rows for op=list.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when rows/columns/values/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, non-list/non-object rows or bad caps.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the profile (runner-injected).", "required": False},
    ],
    "config_schema": [
        {"name": "max_empty_pct", "type": "integer", "label": "Max Empty %", "description": "Empty percentage at/above which a column is flagged (0-100).", "required": False, "default": 20},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum rows profiled (1-200).", "required": False, "default": 100},
        {"name": "max_cols", "type": "integer", "label": "Max Columns", "description": "Maximum columns profiled (1-40).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per value/sample char cap (1-1000).", "required": False, "default": 200},
    ],
}
