MANIFEST = {
    "app_id": "read_from_file",
    "name": "Read From File",
    "description": "Read a bounded window of a file from the local filesystem. "
                   "Returns capped text content with size/line metadata and truncation info. "
                   "Use offset/max_chars to page through large files across turns.",
    "version": "1.1.1",
    "author": "system",
    "icon": "📄",
    "parameters": [
        {
            "name": "filePath",
            "type": "string",
            "description": "Path to the file to read",
            "required": True,
        },
        {
            "name": "offset",
            "type": "integer",
            "description": "Character offset to start reading from (default 0). Use with max_chars to page large files.",
            "required": False,
            "default": 0,
        },
        {
            "name": "max_chars",
            "type": "integer",
            "description": "Maximum characters to return in this window (default 4000, capped).",
            "required": False,
            "default": 4000,
        },
    ],
    "outputs": [
        {
            "name": "content",
            "type": "string",
            "description": "Capped file content window as text (may include truncation marker)",
            "required": True,
        },
        {
            "name": "path",
            "type": "string",
            "description": "Resolved file path",
            "required": True,
        },
        {
            "name": "size",
            "type": "integer",
            "description": "File size in bytes",
            "required": True,
        },
        {
            "name": "size_formatted",
            "type": "string",
            "description": "Human-readable file size",
            "required": True,
        },
        {
            "name": "line_count",
            "type": "integer",
            "description": "Total number of lines in the file",
            "required": True,
        },
        {
            "name": "char_count",
            "type": "integer",
            "description": "Total number of characters in the file",
            "required": True,
        },
        {
            "name": "offset",
            "type": "integer",
            "description": "Character offset of the returned window",
            "required": True,
        },
        {
            "name": "returned_chars",
            "type": "integer",
            "description": "Number of characters in the returned window (excluding marker)",
            "required": True,
        },
        {
            "name": "truncated",
            "type": "boolean",
            "description": "Whether more content remains after this window",
            "required": True,
        },
    ],
    "config_schema": [
        {"name": "fs_allow_roots", "type": "string", "label": "Allowed FS Roots",
         "description": "Comma/newline-separated directories this app may read. Empty = workspace + temp.",
         "required": False, "default": ""},
    ],
}
