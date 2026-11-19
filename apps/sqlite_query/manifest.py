MANIFEST = {
    "app_id": "sqlite_query",
    "name": "SQLite Query",
    "description": "Run SQL queries against a local SQLite database file. "
                   "Supports SELECT and write statements; returns rows/columns "
                   "for result sets and changes for modifications. "
                   "Database paths are confined to allowed roots "
                   "(workspace + temp by default; per-agent fs_allow_roots can add more).",
    "version": "1.1.0",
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
    ],
    "config_schema": [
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
