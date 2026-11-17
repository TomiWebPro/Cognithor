MANIFEST = {
    "app_id": "secret_scan",
    "name": "Secret Scan",
    "description": (
        "Read-only pre-commit credential scanner over explicit text or "
        "path-guarded files: private keys, API/cloud tokens, password/secret "
        "assignments, JWTs and high-entropy candidates -> capped findings with "
        "redacted snippets, an ok flag and a git safety hint. No writes or "
        "execution."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔐",
    "parameters": [
        {"name": "text", "type": "string", "description": "Explicit text/diff to scan (takes priority over paths).", "required": False},
        {"name": "paths", "type": "list", "description": "Path-guarded files/dirs to scan when text is absent.", "required": False},
        {"name": "working_dir", "type": "string", "description": "Root for resolving relative paths (default cwd).", "required": False},
        {"name": "max_findings", "type": "integer", "description": "Max finding rows retained (max 30).", "required": False, "default": 12},
        {"name": "min_entropy", "type": "float", "description": "Shannon entropy threshold for generic candidates (default 4.0).", "required": False, "default": 4.0},
        {"name": "allow_placeholders", "type": "boolean", "description": "Ignore obvious placeholders (example/dummy/xxx/<...>) (default true).", "required": False, "default": True},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when input was scanned (even if findings > 0).", "required": True},
        {"name": "findings", "type": "list", "description": "Capped [{path, line, type, reason, redacted}] rows.", "required": True},
        {"name": "finding_count", "type": "integer", "description": "Number of findings retained.", "required": True},
        {"name": "scanned", "type": "integer", "description": "Number of text units/files actually scanned.", "required": False},
        {"name": "ok", "type": "boolean", "description": "True when finding_count == 0 (safe to commit).", "required": True},
        {"name": "git_hint", "type": "string", "description": "Capped 'review before git commit' hint when findings exist.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when findings or input were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty input, unreadable/outside-root path or bad params.", "required": False},
    ],
    "config_schema": [
        {"name": "fs_allow_roots", "type": "string", "label": "Allowed Roots", "description": "Roots a scanned path must stay inside (workspace + temp by default).", "required": False, "default": ""},
        {"name": "max_findings", "type": "integer", "label": "Max Findings", "description": "Maximum finding rows retained (1-30).", "required": False, "default": 12},
        {"name": "max_file_bytes", "type": "integer", "label": "Max File Bytes", "description": "Cap on bytes read per file (max 512000).", "required": False, "default": 200000},
    ],
}
