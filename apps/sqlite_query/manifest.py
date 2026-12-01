MANIFEST = {
    "app_id": "sqlite_query",
    "name": "SQLite Query",
    "description": "Run SQL queries against a local SQLite database file. "
                   "Read-only by default: writes require allow_write=true AND "
                   "confirm_write=true. Returns rows/columns for result sets "
                   "and changes for explicit writes. "
                   "Database paths are confined to allowed roots "
                   "(workspace + temp by default; per-agent fs_allow_roots can add more).",
    "version": "1.2.0",
    "author": "system",
    "icon": "🗄️",
    "parameters": [
        {
            "name": "dbPath",
            "type": "string",
            "description": "Path to the SQLite database file",
            "required": True,
        },
        {
            "name": "query",
            "type": "string",
            "description": "SQL statement to execute",
            "required": True,
        },
        {
            "name": "queryParams",
            "type": "list",
            "description": "Optional positional parameters for parameterized queries",
            "required": False,
            "default": [],
        },
        {
            "name": "max_rows",
            "type": "integer",
            "description": "Maximum number of rows to return for result sets",
            "required": False,
            "default": 50,
        },
        {
            "name": "allow_write",
            "type": "boolean",
            "description": "Opt in to a read-write connection (default false = read-only). Still requires confirm_write=true.",
            "required": False,
            "default": False,
        },
        {
            "name": "confirm_write",
            "type": "boolean",
            "description": "Must be true together with allow_write=true to actually execute writes",
            "required": False,
            "default": False,
        },
        {
            "name": "timeout_seconds",
            "type": "number",
            "description": "Execution deadline in seconds (clamped 1-15, default 2)",
            "required": False,
            "default": 2,
        },
    ],
    "outputs": [
        {
            "name": "columns",
            "type": "list",
            "description": "Column names for result-set queries",
            "required": False,
        },
        {
            "name": "rows",
            "type": "list",
            "description": "Result rows (truncated to max_rows)",
            "required": False,
        },
        {
            "name": "row_count",
            "type": "integer",
            "description": "Number of rows returned",
            "required": False,
        },
        {
            "name": "changes",
            "type": "integer",
            "description": "Rows affected by write statements",
            "required": False,
        },
        {
            "name": "query_mode",
            "type": "string",
            "description": "read-only or write - the mode the statement ran in",
            "required": False,
        },
    ],
    "config_schema": [
        {
            "name": "allow_write",
            "type": "boolean",
            "label": "Allow Writes",
            "description": "Per-agent default for write mode; still requires per-call confirm_write=true.",
            "required": False,
            "default": False,
        },
        {
            "name": "fs_allow_roots",
            "type": "string",
            "label": "Allowed Roots",
            "description": "Comma-separated roots a database path must stay inside (workspace + temp by default).",
            "required": False,
            "default": "",
        },
    ],
}
