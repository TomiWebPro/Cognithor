MANIFEST = {
    "app_id": "edit_file",
    "name": "Edit File",
    "description": "Edit a text file by replacing an exact string match with new text. "
                   "Useful for targeted changes without rewriting the whole file.",
    "version": "1.0.0",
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
}
