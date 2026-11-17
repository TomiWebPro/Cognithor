MANIFEST = {
    "app_id": "text_diff",
    "name": "Text Diff",
    "description": "Unified diff of two texts or two working-dir files (stdlib difflib) for verifying edits in coding loops. "
                   "Inputs are capped, output is line-capped, and file reads go through the shared path guard "
                   "(per-agent config: working_dir + allowed_roots). No shell, no writes, no network.",
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔀",
    "parameters": [
        {"name": "a", "type": "string", "description": "'Before' text (inline).", "required": False, "default": ""},
        {"name": "b", "type": "string", "description": "'After' text (inline).", "required": False, "default": ""},
        {"name": "a_path", "type": "string", "description": "Optional path to read 'before' from (working-dir scoped).", "required": False, "default": ""},
        {"name": "b_path", "type": "string", "description": "Optional path to read 'after' from (working-dir scoped).", "required": False, "default": ""},
        {"name": "a_label", "type": "string", "description": "Label for the before side.", "required": False, "default": "before"},
        {"name": "b_label", "type": "string", "description": "Label for the after side.", "required": False, "default": "after"},
        {"name": "context_lines", "type": "integer", "description": "Diff context lines (0-20).", "required": False, "default": 3},
        {"name": "max_lines", "type": "integer", "description": "Diff line cap (1-400).", "required": False, "default": 120},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a diff was computed.", "required": True},
        {"name": "changed", "type": "boolean", "description": "Whether the two inputs differ.", "required": True},
        {"name": "diff", "type": "string", "description": "Unified diff text (possibly truncated).", "required": False},
        {"name": "lines_added", "type": "integer", "description": "Count of + lines (headers excluded).", "required": False},
        {"name": "lines_removed", "type": "integer", "description": "Count of - lines (headers excluded).", "required": False},
        {"name": "hunk_count", "type": "integer", "description": "Number of @@ hunks.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "Whether input or output was capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error message on missing/invalid inputs.", "required": False},
    ],
    "config_schema": [
        {
            "name": "working_dir",
            "type": "string",
            "label": "Working Directory",
            "description": "Default directory that relative a_path/b_path values resolve against.",
            "required": False,
            "default": ".",
        },
        {
            "name": "allowed_roots",
            "type": "string",
            "label": "Allowed Roots",
            "description": "Optional comma-separated roots that file paths must resolve under (workspace + temp allowed by default).",
            "required": False,
            "default": "",
        },
    ],
}
