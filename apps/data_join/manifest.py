MANIFEST = {
    "app_id": "data_join",
    "name": "Data Join",
    "description": (
        "Compose app outputs: join / union / intersect / dedupe named row-sets "
        "held in tab state (the {column:value} rows csv_table/sqlite_query emit). "
        "Supports inner/left/right hash joins on a key and capped, tab-readable "
        "previews. Deterministic, read-only, no filesystem/network I/O."
    ),
    "version": "1.0.0",
    "author": "media",
    "icon": "🧩",
    "parameters": [
        {
            "name": "op",
            "type": "string",
            "description": "load|join|union|intersect|dedupe|list|clear (default list).",
            "required": False,
            "default": "list",
            "enum": ["load", "join", "union", "intersect", "dedupe", "list", "clear"],
        },
        {"name": "name", "type": "string", "description": "Row-set name for op=load.", "required": False, "default": ""},
        {
            "name": "rows",
            "type": "list",
            "description": "List of flat {column:value} rows for op=load (JSON string also accepted).",
            "required": False,
            "default": [],
        },
        {
            "name": "seedSets",
            "type": "list",
            "description": "Optional {name, rows} list used to seed state when none is held.",
            "required": False,
            "default": [],
        },
        {"name": "left", "type": "string", "description": "Name of the left row-set.", "required": False, "default": ""},
        {"name": "right", "type": "string", "description": "Name of the right row-set.", "required": False, "default": ""},
        {
            "name": "on",
            "type": "string",
            "description": "Key column present in both sets (also the dedupe key).",
            "required": False,
            "default": "id",
        },
        {
            "name": "how",
            "type": "string",
            "description": "inner|left|right join semantics (default inner).",
            "required": False,
            "default": "inner",
            "enum": ["inner", "left", "right"],
        },
        {"name": "max_sets", "type": "integer", "description": "Max named row-sets held (hard cap 20).", "required": False, "default": 8},
        {"name": "max_rows", "type": "integer", "description": "Max output rows returned (hard cap 200).", "required": False, "default": 50},
        {"name": "max_chars", "type": "integer", "description": "Max characters in the tab preview (hard cap 8000).", "required": False, "default": 4000},
        {"name": "timeout_seconds", "type": "integer", "description": "Soft wall-clock budget for the operation (hard cap 30).", "required": False, "default": 5},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "sets", "type": "list", "description": "Capped [{name, rows, columns}] summaries currently held.", "required": False},
        {"name": "columns", "type": "list", "description": "Output column names.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped output rows (flat {column:value} dicts).", "required": False},
        {"name": "row_count", "type": "integer", "description": "Output rows before the return cap.", "required": False},
        {"name": "preview", "type": "string", "description": "Capped, tab-readable text preview of the output rows.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "Whether sets, rows, cells or preview were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on missing set, absent key, bad rows or invalid op.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the op (runner-injected).", "required": False},
        {"name": "sets_state", "type": "object", "description": "Full {name: rows} state (per-agent/per-tab); pass it back as `sets_state` for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum output rows kept (1-200).", "required": False, "default": 50},
        {"name": "max_sets", "type": "integer", "label": "Max Sets", "description": "Maximum named row-sets held (1-20).", "required": False, "default": 8},
    ],
}
