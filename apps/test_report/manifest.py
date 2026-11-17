MANIFEST = {
    "app_id": "test_report",
    "name": "Test Report",
    "description": (
        "Read-only parser for test-command output: extract passed/failed/error/"
        "skipped counts and a capped failing-test list with reasons and "
        "snippets, plus an ok flag. Input is explicit text or a path-guarded "
        "log file; no code execution."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧪",
    "parameters": [
        {"name": "text", "type": "string", "description": "Explicit test log text (takes priority over path).", "required": False},
        {"name": "path", "type": "string", "description": "Path-guarded file containing test log output (used when text is absent).", "required": False, "default": ""},
        {"name": "max_failures", "type": "integer", "description": "Max failing-test rows retained (max 30).", "required": False, "default": 12},
        {"name": "max_snippet_chars", "type": "integer", "description": "Chars per failure snippet (max 1000).", "required": False, "default": 300},
        {"name": "max_chars", "type": "integer", "description": "Total parsed text cap (max 20000).", "required": False, "default": 8000},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a test log was parsed.", "required": True},
        {"name": "passed", "type": "integer", "description": "Passed test count.", "required": False},
        {"name": "failed", "type": "integer", "description": "Failed test count.", "required": False},
        {"name": "errors", "type": "integer", "description": "Error count.", "required": False},
        {"name": "skipped", "type": "integer", "description": "Skipped test count.", "required": False},
        {"name": "ok", "type": "boolean", "description": "True when failed=0 and errors=0.", "required": True},
        {"name": "failures", "type": "list", "description": "Capped [{name, reason, snippet}] failing-test rows.", "required": False},
        {"name": "summary", "type": "string", "description": "Compact one-line pass/fail summary.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "Whether failures or text were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error when no input, unreadable path or no result lines found.", "required": False},
    ],
    "config_schema": [
        {"name": "fs_allow_roots", "type": "string", "label": "Allowed Roots", "description": "Roots a log file path must stay inside (workspace + temp by default).", "required": False, "default": ""},
        {"name": "max_failures", "type": "integer", "label": "Max Failures", "description": "Maximum failing-test rows retained (1-30).", "required": False, "default": 12},
        {"name": "max_file_bytes", "type": "integer", "label": "Max File Bytes", "description": "Cap on the log file bytes read (max 512000).", "required": False, "default": 200000},
    ],
}
