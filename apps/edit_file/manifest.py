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
            "description": "Exact text to find in the file (optional when using startLine/endLine, insertAfterLine, or edits)",
            "required": False,
        },
        {
            "name": "newString",
            "type": "string",
            "description": "Replacement or inserted text (optional when using edits)",
            "required": False,
        },
        {
            "name": "edits",
            "type": "array",
            "description": "List of {oldString/newString, startLine/endLine/newString, or insertAfterLine/newString} edits applied sequentially in one call",
            "required": False,
        },
        {
            "name": "startLine",
            "type": "integer",
            "description": "1-indexed start line for line-range replacement (use with endLine and newString)",
            "required": False,
        },
        {
            "name": "endLine",
            "type": "integer",
            "description": "1-indexed inclusive end line for line-range replacement",
            "required": False,
        },
        {
            "name": "insertAfterLine",
            "type": "integer",
            "description": "Insert newString after this 1-indexed line (0 = prepend at top of file)",
            "required": False,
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
