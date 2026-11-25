MANIFEST = {
    "app_id": "file_search",
    "name": "File Search",
    "description": "Search the local filesystem for files and directories whose "
                   "name matches a pattern (glob like '*.py' or plain substring). "
                   "Returns matching paths with size and type metadata.",
    "version": "1.0.1",
    "author": "system",
    "icon": "🔍",
    "parameters": [
        {
            "name": "query",
            "type": "string",
            "description": "Name pattern to match: a glob (e.g. '*.py', 'notes*') "
                           "or a plain substring (e.g. 'report'). Matched against "
                           "file and directory names.",
            "required": True,
        },
        {
            "name": "path",
            "type": "string",
            "description": "Root directory to search recursively",
            "required": False,
            "default": ".",
        },
        {
            "name": "max_results",
            "type": "integer",
            "description": "Maximum number of matches to return",
            "required": False,
            "default": 50,
        },
        {
            "name": "case_sensitive",
            "type": "boolean",
            "description": "Match names case-sensitively",
            "required": False,
            "default": False,
        },
    ],
    "outputs": [
        {
            "name": "matches",
            "type": "list",
            "description": "Matching entries with path, name, type, and size "
                           "(tab state stores a capped preview with counts)",
            "required": True,
        },
        {
            "name": "match_count",
            "type": "integer",
            "description": "Total number of matches found",
            "required": True,
        },
        {
            "name": "search_root",
            "type": "string",
            "description": "Absolute path of the searched root directory",
            "required": True,
        },
    ],
    "config_schema": [
        {"name": "fs_allow_roots", "type": "string", "label": "Allowed FS Roots",
         "description": "Comma/newline-separated directories this app may search. Empty = workspace + temp.",
         "required": False, "default": ""},
    ],
}