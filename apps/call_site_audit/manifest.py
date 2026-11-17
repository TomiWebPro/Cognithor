MANIFEST = {
    "app_id": "call_site_audit",
    "name": "Call Site Audit",
    "description": (
        "Read-only AST call-site auditor: given a target function name and its "
        "new signature, scan path-guarded Python files for calls and classify "
        "each ok/too_many_positional/missing_required/unknown_keyword/"
        "unresolved, with a safe flag and a ready-to-paste read_from_file hint. "
        "No execution, no writes, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📞",
    "parameters": [
        {"name": "op", "type": "string", "description": "audit|clear (default audit).", "required": False, "default": "audit", "enum": ["audit", "clear"]},
        {"name": "func", "type": "string", "description": "Target function name (or attribute) whose calls are checked.", "required": False, "default": ""},
        {"name": "required_pos", "type": "integer", "description": "Required positional params in the new signature (0-32).", "required": False, "default": 0},
        {"name": "optional_pos", "type": "integer", "description": "Additional optional positional params (0-32).", "required": False, "default": 0},
        {"name": "keywords", "type": "list", "description": "Allowed keyword parameter names in the new signature.", "required": False, "default": []},
        {"name": "required_keywords", "type": "list", "description": "Keyword params that must be supplied at every call.", "required": False, "default": []},
        {"name": "module", "type": "string", "description": "Optional qualifier: only match calls like <module>.<func> (default any).", "required": False, "default": ""},
        {"name": "paths", "type": "string", "description": "Comma-separated relative files/dirs to scan (default whole working_dir).", "required": False, "default": ""},
        {"name": "working_dir", "type": "string", "description": "Base dir for relative paths (default runner working_dir).", "required": False, "default": ""},
        {"name": "file_glob", "type": "string", "description": "Filename glob for scanned files (default *.py).", "required": False, "default": "*.py"},
        {"name": "exclude_dirs", "type": "list", "description": "Dir names skipped while walking (default .git/__pycache__/venv).", "required": False, "default": [".git", "__pycache__", "venv", ".venv", "node_modules"]},
        {"name": "max_files", "type": "integer", "description": "Max files parsed (1-200).", "required": False, "default": 80},
        {"name": "max_findings", "type": "integer", "description": "Max findings emitted (1-200).", "required": False, "default": 80},
        {"name": "max_chars", "type": "integer", "description": "Per snippet/reason char cap (max 1000).", "required": False, "default": 300},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when an audit completed (an unsafe result is valid).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "func", "type": "string", "description": "Target function checked.", "required": False},
        {"name": "safe", "type": "boolean", "description": "True when no unsafe call sites were found.", "required": False},
        {"name": "scanned_files", "type": "integer", "description": "Number of files parsed.", "required": False},
        {"name": "call_count", "type": "integer", "description": "Matching call expressions found.", "required": False},
        {"name": "ok_count", "type": "integer", "description": "Calls classified ok.", "required": False},
        {"name": "unsafe_count", "type": "integer", "description": "Calls classified unsafe (any non-ok, non-unresolved status).", "required": False},
        {"name": "findings", "type": "list", "description": "Capped [{file, line, status, reason, snippet}] rows, unsafe first.", "required": False},
        {"name": "unsafe_files", "type": "list", "description": "Capped distinct files having an unsafe call.", "required": False},
        {"name": "focus_hint", "type": "string", "description": "Ready-to-paste read_from_file params for the first unsafe call.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/findings/snippets were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on missing/invalid func, path-guard denial or no files.", "required": False},
    ],
    "config_schema": [
        {"name": "max_files", "type": "integer", "label": "Max Files", "description": "Maximum files parsed (1-200).", "required": False, "default": 80},
        {"name": "max_findings", "type": "integer", "label": "Max Findings", "description": "Maximum findings emitted (1-200).", "required": False, "default": 80},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per snippet/reason char cap (max 1000).", "required": False, "default": 300},
    ],
}
