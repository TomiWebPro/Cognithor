MANIFEST = {
    "app_id": "commit_message",
    "name": "Commit Message",
    "description": (
        "Read-only commit-message drafter over a unified diff (text_diff/git diff): "
        "extract changed files and hunk/add/delete counts, infer a conventional-commit "
        "type and scope, and emit a capped type(scope): subject + body + footer ready "
        "to paste into git. An optional secret_ok flag gates a ready verdict. No "
        "execution, no commits."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📝",
    "parameters": [
        {"name": "text", "type": "string", "description": "Explicit unified-diff text (takes priority over path).", "required": False},
        {"name": "path", "type": "string", "description": "Path-guarded diff file used when text is absent.", "required": False, "default": ""},
        {"name": "working_dir", "type": "string", "description": "Root for resolving relative paths (default cwd).", "required": False},
        {"name": "type_hint", "type": "string", "description": "Override inferred type.", "required": False, "default": "", "enum": ["", "feat", "fix", "docs", "refactor", "test", "chore", "perf", "build", "ci"]},
        {"name": "scope", "type": "string", "description": "Explicit scope override (else inferred from paths).", "required": False, "default": ""},
        {"name": "secret_ok", "type": "boolean", "description": "Pass secret_scan.ok; false -> ready=false + review footer (default true).", "required": False, "default": True},
        {"name": "max_diff_chars", "type": "integer", "description": "Total diff text cap (max 40000).", "required": False, "default": 8000},
        {"name": "max_files", "type": "integer", "description": "Max changed-file rows retained (max 30).", "required": False, "default": 12},
        {"name": "max_body_lines", "type": "integer", "description": "Max body bullet lines (max 30).", "required": False, "default": 10},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a diff was parsed and a message drafted.", "required": True},
        {"name": "type", "type": "string", "description": "Inferred/overridden conventional type.", "required": False},
        {"name": "scope", "type": "string", "description": "Inferred/overridden scope (may be empty).", "required": False},
        {"name": "subject", "type": "string", "description": "Capped imperative subject line.", "required": False},
        {"name": "body", "type": "list", "description": "Capped bullet lines summarising per-file changes.", "required": False},
        {"name": "footer", "type": "string", "description": "Review/empty footer; carries the safety warning when secret_ok is false.", "required": False},
        {"name": "message", "type": "string", "description": "Full capped ready-to-paste commit message.", "required": True},
        {"name": "files_changed", "type": "list", "description": "Capped [{path, added, deleted}] changed-file rows.", "required": False},
        {"name": "ready", "type": "boolean", "description": "False when secret_ok is false or no recognizable diff was found.", "required": True},
        {"name": "truncated", "type": "boolean", "description": "True when diff/files/body were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty input, unreadable/outside-root path or no diff lines.", "required": False},
    ],
    "config_schema": [
        {"name": "fs_allow_roots", "type": "string", "label": "Allowed Roots", "description": "Roots a diff-file path must stay inside (workspace + temp by default).", "required": False, "default": ""},
        {"name": "max_diff_chars", "type": "integer", "label": "Max Diff Chars", "description": "Cap on diff text parsed (max 40000).", "required": False, "default": 8000},
        {"name": "max_files", "type": "integer", "label": "Max Files", "description": "Maximum changed-file rows retained (1-30).", "required": False, "default": 12},
    ],
}
