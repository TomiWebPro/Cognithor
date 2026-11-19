MANIFEST = {
    "app_id": "code_grep",
    "name": "Code Grep",
    "description": "Bounded literal/regex content search across working-dir files (path-guarded): find symbols, strings and call sites by file:line. "
                   "Read-only, stdlib-only (os.walk + re), with file/match/line/byte caps. No shell, no writes, no network. "
                   "Regex queries are ReDoS-guarded: match text is capped, a wall-clock budget bounds the scan, and "
                   "catastrophic nested-quantifier patterns are rejected. "
                   "Per-agent config: working_dir + allowed_roots + exclude_dirs.",
    "version": "1.0.1",
    "author": "ideate",
    "icon": "🔍",
    "parameters": [
        {"name": "query", "type": "string", "description": "Literal text or regex pattern to find (catastrophic nested-quantifier patterns are rejected).", "required": False, "default": ""},
        {"name": "regex", "type": "boolean", "description": "Treat query as a regex (else literal substring).", "required": False, "default": False},
        {"name": "case_sensitive", "type": "boolean", "description": "Case-sensitive matching (default false).", "required": False, "default": False},
        {"name": "path", "type": "string", "description": "Root to search, resolved through the path guard (default working_dir).", "required": False, "default": ""},
        {"name": "file_glob", "type": "string", "description": "Optional filename glob, e.g. '*.py'.", "required": False, "default": ""},
        {"name": "max_files", "type": "integer", "description": "Max files scanned (cap 300).", "required": False, "default": 100},
        {"name": "max_matches", "type": "integer", "description": "Max matches returned (cap 200).", "required": False, "default": 60},
        {"name": "context_lines", "type": "integer", "description": "Lines of context per match (0-3).", "required": False, "default": 0},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a search was run.", "required": True},
        {"name": "matches", "type": "list", "description": "Capped [{path, line, text}] match rows.", "required": False},
        {"name": "match_count", "type": "integer", "description": "Matches found before the return cap.", "required": False},
        {"name": "files_scanned", "type": "integer", "description": "Number of files actually scanned.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "Whether files, matches or per-file bytes were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error for empty query, bad regex or path-guard denial.", "required": False},
    ],
    "config_schema": [
        {
            "name": "working_dir",
            "type": "string",
            "label": "Working Directory",
            "description": "Default search root; relative paths resolve against it.",
            "required": False,
            "default": ".",
        },
        {
            "name": "allowed_roots",
            "type": "string",
            "label": "Allowed Roots",
            "description": "Comma-separated roots the search tree must stay inside (workspace + temp by default).",
            "required": False,
            "default": "",
        },
        {
            "name": "exclude_dirs",
            "type": "string",
            "label": "Excluded Directories",
            "description": "Comma-separated directory names to prune (adds to .git, __pycache__, node_modules, .venv).",
            "required": False,
            "default": "",
        },
    ],
}
