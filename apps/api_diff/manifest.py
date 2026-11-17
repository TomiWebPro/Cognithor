MANIFEST = {
    "app_id": "api_diff",
    "name": "API Diff",
    "description": (
        "Read-only public-API surface snapshot + breaking-change guard: snapshot "
        "public symbols/signatures/exports from path-guarded Python files, then "
        "diff a later revision into capped removed/signature_changed/export_removed "
        "findings with a safe flag and ready-to-paste call_site_audit params. "
        "AST only, no execution, no writes, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧬",
    "parameters": [
        {"name": "op", "type": "string", "description": "snapshot|diff|clear (default snapshot).", "required": False, "default": "snapshot", "enum": ["snapshot", "diff", "clear"]},
        {"name": "path", "type": "string", "description": "Python file or directory root, resolved through the path guard (default working_dir).", "required": False, "default": ""},
        {"name": "name", "type": "string", "description": "Label for the stored baseline (default 'baseline').", "required": False, "default": "baseline"},
        {"name": "surface_state", "type": "string", "description": "JSON of a prior surface snapshot to seed/transplant state (wins over tab state).", "required": False},
        {"name": "file_glob", "type": "string", "description": "Filename glob when path is a directory (default *.py).", "required": False, "default": "*.py"},
        {"name": "exclude_dirs", "type": "list", "description": "Directory names skipped while walking (default .git/__pycache__/venv).", "required": False, "default": [".git", "__pycache__", "venv", ".venv", "node_modules"]},
        {"name": "public_only", "type": "boolean", "description": "Ignore underscore-prefixed symbols (default true).", "required": False, "default": True},
        {"name": "respect_all", "type": "boolean", "description": "When __all__ exists, treat it as the public export set (default true).", "required": False, "default": True},
        {"name": "max_files", "type": "integer", "description": "Max files parsed (1-300).", "required": False, "default": 100},
        {"name": "max_symbols", "type": "integer", "description": "Max surface symbols retained (1-400).", "required": False, "default": 200},
        {"name": "max_findings", "type": "integer", "description": "Max diff findings emitted (1-120).", "required": False, "default": 60},
        {"name": "max_chars", "type": "integer", "description": "Per detail/hint char cap (max 1000).", "required": False, "default": 300},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a snapshot or diff completed (an unsafe diff is valid).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Baseline label.", "required": False},
        {"name": "symbol_count", "type": "integer", "description": "Symbols in the current (or snapshotted) surface.", "required": False},
        {"name": "previous_count", "type": "integer", "description": "Symbols in the stored baseline (diff only).", "required": False},
        {"name": "added_count", "type": "integer", "description": "Additions found in diff.", "required": False},
        {"name": "removed_count", "type": "integer", "description": "Removals found in diff.", "required": False},
        {"name": "changed_count", "type": "integer", "description": "Signature/kind/export changes found in diff.", "required": False},
        {"name": "findings", "type": "list", "description": "Capped [{name, file, kind, change, detail, risk}] rows, breaking first.", "required": False},
        {"name": "safe", "type": "boolean", "description": "True when no high/medium-risk finding fired.", "required": False},
        {"name": "breaking_count", "type": "integer", "description": "Findings with risk high or medium.", "required": False},
        {"name": "call_site_hints", "type": "list", "description": "Capped ready-to-paste call_site_audit params objects for each breaking callable.", "required": False},
        {"name": "focus_hint", "type": "string", "description": "Ready-to-paste read_from_file params for the first breaking symbol.", "required": False},
        {"name": "surface_json", "type": "string", "description": "Capped JSON of the current surface (paste into surface_state for a new baseline).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/symbols/findings/details were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on missing baseline, path-guard denial, syntax error or bad surface_state.", "required": False},
    ],
    "config_schema": [
        {"name": "working_dir", "type": "string", "label": "Working Directory", "description": "Default path root; relative paths resolve against it.", "required": False, "default": "."},
        {"name": "max_files", "type": "integer", "label": "Max Files", "description": "Maximum files parsed (1-300).", "required": False, "default": 100},
        {"name": "max_symbols", "type": "integer", "label": "Max Symbols", "description": "Maximum surface symbols retained (1-400).", "required": False, "default": 200},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per detail/hint char cap (max 1000).", "required": False, "default": 300},
    ],
}
