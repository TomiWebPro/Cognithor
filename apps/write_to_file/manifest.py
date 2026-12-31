MANIFEST = {
    "app_id": "write_to_file",
    "name": "Write To File",
    "description": "Write content to a file on the local filesystem. "
                   "Can create new files or overwrite existing ones. "
                   "Payloads are capped at 1 MiB (configurable downward via app config "
                   "`max_file_bytes`) to keep turns responsive.",
    "version": "1.0.1",
    "author": "system",
    "icon": "📝",
    "parameters": [
        {
            "name": "filePath",
            "type": "string",
            "description": "Path to the file to write",
            "required": True,
        },
        {
            "name": "content",
            "type": "string",
            "description": "Content to write or append to the file",
            "required": True,
        },
        {
            "name": "append",
            "type": "boolean",
            "description": "When true, append content to the end of the file instead of overwriting",
            "required": False,
            "default": False,
        },
    ],
    "outputs": [
        {
            "name": "path",
            "type": "string",
            "description": "Absolute path of the written file",
            "required": True,
        },
        {
            "name": "bytes_written",
            "type": "integer",
            "description": "Number of bytes written",
            "required": True,
        },
    ],
    "config_schema": [
        {"name": "fs_allow_roots", "type": "string", "label": "Allowed FS Roots",
         "description": "Comma/newline-separated directories this app may write. Empty = workspace + temp.",
         "required": False, "default": ""},
        {"name": "max_file_bytes", "type": "integer", "label": "Max File Bytes",
         "description": "Lower the 1 MiB per-write payload cap (cannot raise it).",
         "required": False, "default": 1048576},
    ],
}
