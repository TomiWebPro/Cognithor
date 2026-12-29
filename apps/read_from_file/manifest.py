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
            "description": "Maximum characters to return in this window (default: whole file, capped at 512000).",
            "required": False,
            "default": 512000,
        },
        {
            "name": "start_line",
            "type": "integer",
            "description": "1-based first line to show: you choose which section of the file to view instead of paging blind by chars.",
            "required": False,
        },
        {
            "name": "end_line",
            "type": "integer",
            "description": "1-based last line to show (inclusive); caps the window at that line's end.",
            "required": False,
        },
        {
            "name": "confirm_large",
            "type": "boolean",
            "description": "Set true to load a huge file's default window after the gate prompt (files over 256KB otherwise require a line range or this confirmation).",
            "required": False,
            "default": False,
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
