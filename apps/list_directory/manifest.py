MANIFEST = {
    "app_id": "list_directory",
    "name": "List Directory",
    "description": "List the contents of a directory on the local filesystem. "
                   "Returns file and folder names with metadata such as size.",
    "version": "1.0.0",
    "author": "system",
    "icon": "📁",
    "parameters": [
        {
            "name": "path",
            "type": "string",
            "description": "Path to the directory to list",
            "required": True,
        },
        {
            "name": "offset",
            "type": "integer",
            "description": "Start index for paginated listing (default 0)",
            "required": False,
            "default": 0,
        },
        {
            "name": "limit",
            "type": "integer",
            "description": "Max entries to return in one page (default 200, max 200)",
            "required": False,
            "default": 200,
        }
    ],
    "outputs": [
        {
            "name": "entries",
            "type": "string",
            "description": "Directory listing with file names, types, and sizes",
            "required": True,
        }
    ],
    "config_schema": [
        {"name": "fs_allow_roots", "type": "string", "label": "Allowed FS Roots",
         "description": "Comma/newline-separated directories this app may list. Empty = workspace + temp.",
         "required": False, "default": ""},
    ],
}
