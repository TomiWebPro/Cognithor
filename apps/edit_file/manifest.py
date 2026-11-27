MANIFEST = {
    "app_id": "edit_file",
    "name": "Edit File",
    "description": "Edit a text file by replacing an exact string match with new text. "
                   "Useful for targeted changes without rewriting the whole file. "
                   "Source and rewritten files are capped at 1 MiB (configurable downward "
                   "via app config `max_file_bytes`) to keep turns responsive.",
    "version": "1.0.1",
    "author": "system",
    "icon": "✏️",
    "parameters": [
        {
            "name": "filePath",
            "type": "string",
            "description": "Path to the file to edit",
            "required": True,
        },
        {
            "name": "oldString",
            "type": "string",
            "description": "Exact text to find in the file",
            "required": True,
        },
        {
            "name": "newString",
            "type": "string",
            "description": "Replacement text (must differ from oldString)",
            "required": True,
        },
        {
            "name": "replaceAll",
            "type": "boolean",
            "description": "Replace every occurrence when true. When false, oldString must occur exactly once.",
            "required": False,
            "default": False,
        },
    ],
    "outputs": [
        {
            "name": "path",
            "type": "string",
            "description": "Absolute path of the edited file",
            "required": True,
        },
        {
            "name": "replacements",
            "type": "integer",
            "description": "Number of replacements made",
            "required": True,
        },
    ],
    "config_schema": [
        {"name": "fs_allow_roots", "type": "string", "label": "Allowed FS Roots",
         "description": "Comma/newline-separated directories this app may edit. Empty = workspace + temp.",
         "required": False, "default": ""},
        {"name": "max_file_bytes", "type": "integer", "label": "Max File Bytes",
         "description": "Lower the 1 MiB per-edit file cap (cannot raise it).",
         "required": False, "default": 1048576},
    ],
}
