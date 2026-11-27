MANIFEST = {
    "app_id": "file_watch",
    "name": "File Watch",
    "description": "Snapshot a file or directory and detect changes (added, removed, "
                   "modified) by comparing against a previous snapshot. Pass back the "
                   "returned snapshot as 'previous_snapshot' on subsequent executes to "
                   "see what changed. Scan collection is capped (default 2000 entries, "
                   "config may only tighten via max_scan_entries); results and persisted "
                   "state are bounded to a deterministic sample with real counts and "
                   "truncation flags.",
    "version": "1.0.2",
    "author": "system",
    "icon": "👁️",
    "parameters": [
        {
            "name": "path",
            "type": "string",
            "description": "File or directory path to watch/snapshot",
            "required": True,
        },
        {
            "name": "recursive",
            "type": "boolean",
            "description": "When watching a directory, include subdirectories recursively",
            "required": False,
            "default": False,
        },
        {
            "name": "include_hidden",
            "type": "boolean",
            "description": "Include hidden entries (names starting with '.')",
            "required": False,
            "default": False,
        },
        {
            "name": "previous_snapshot",
            "type": "object",
            "description": "Snapshot returned by a prior execute to compare against",
            "required": False,
        },
    ],
    "outputs": [
        {
            "name": "snapshot",
            "type": "object",
            "description": "Bounded snapshot sample mapping relative paths to {type, size, mtime} (see entry_count, snapshot_truncated)",
            "required": True,
        },
        {
            "name": "changes",
            "type": "object",
            "description": "Diff against previous_snapshot: added, removed, modified lists",
            "required": True,
        },
        {
            "name": "has_changes",
            "type": "boolean",
            "description": "True if any changes were detected (or no previous snapshot given)",
            "required": True,
        },
    ],
    "config_schema": [
        {"name": "fs_allow_roots", "type": "string", "label": "Allowed FS Roots",
         "description": "Comma/newline-separated directories this app may watch. Empty = workspace + temp.",
         "required": False, "default": ""},
        {"name": "max_scan_entries", "type": "integer", "label": "Max Scan Entries",
         "description": "Hard cap on entries stat-ed per snapshot (1-2000, default 2000).",
         "required": False, "default": 2000},
    ],
}
