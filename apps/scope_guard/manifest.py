MANIFEST = {
    "app_id": "scope_guard",
    "name": "Scope Guard",
    "description": (
        "Read-only change-scope gate: parse a unified diff, classify each changed "
        "path against named deny/allow globs plus traversal and generated-file "
        "guards, emit capped in/out-of-scope findings, a clean flag and a focus "
        "hint. Path-guarded, stdlib, no execution/no writes."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🛡️",
    "parameters": [
        {"name": "op", "type": "string", "description": "define|check|list|clear (default check).", "required": False, "default": "check", "enum": ["define", "check", "list", "clear"]},
        {"name": "scope_id", "type": "string", "description": "Named scope (default 'default').", "required": False, "default": "default"},
        {"name": "text", "type": "string", "description": "Unified diff text (primary offline path).", "required": False},
        {"name": "path", "type": "string", "description": "Path-guarded file containing a unified diff (e.g. saved text_diff output).", "required": False},
        {"name": "working_dir", "type": "string", "description": "Base dir for relative `path` (default runner working_dir).", "required": False, "default": ""},
        {"name": "allow_globs", "type": "list", "description": "Paths matching at least one glob are in scope; empty = allow all not denied. Used by define/check.", "required": False},
        {"name": "deny_globs", "type": "list", "description": "Paths matching any glob are out of scope; checked first. Defaults to generated/secret files on define.", "required": False},
        {"name": "max_files", "type": "integer", "description": "Max changed files parsed (1-100).", "required": False, "default": 40},
        {"name": "max_findings", "type": "integer", "description": "Max findings emitted (1-100).", "required": False, "default": 40},
        {"name": "max_chars", "type": "integer", "description": "Per reason/path char cap (max 1000).", "required": False, "default": 300},
        {"name": "max_scopes", "type": "integer", "description": "Max named scopes retained (1-30).", "required": False, "default": 12},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op applied (an out-of-scope verdict is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "scope_id", "type": "string", "description": "Named scope affected.", "required": False},
        {"name": "clean", "type": "boolean", "description": "True when every changed path is in scope (out_scope_count == 0).", "required": False},
        {"name": "changed_count", "type": "integer", "description": "Number of changed file paths parsed from the diff.", "required": False},
        {"name": "in_scope_count", "type": "integer", "description": "Paths classified in.", "required": False},
        {"name": "out_scope_count", "type": "integer", "description": "Paths classified out.", "required": False},
        {"name": "findings", "type": "list", "description": "Capped [{path, decision, rule, reason}] rows.", "required": False},
        {"name": "out_paths", "type": "list", "description": "Capped list of out-of-scope paths (ready to narrow/revert).", "required": False},
        {"name": "allow_globs", "type": "list", "description": "Effective allow globs used for the check.", "required": False},
        {"name": "deny_globs", "type": "list", "description": "Effective deny globs used for the check.", "required": False},
        {"name": "focus_hint", "type": "string", "description": "Ready-to-paste read_from_file params sketch for the first out-of-scope path.", "required": False},
        {"name": "scopes", "type": "list", "description": "Capped [{scope_id, allow, deny}] overview (list).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/findings/scopes/text were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty/no-diff input, path-guard denial or malformed globs.", "required": False},
    ],
    "config_schema": [
        {"name": "max_findings", "type": "integer", "label": "Max Findings", "description": "Maximum findings emitted (1-100).", "required": False, "default": 40},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per reason/path char cap (max 1000).", "required": False, "default": 300},
        {"name": "max_scopes", "type": "integer", "label": "Max Scopes", "description": "Maximum named scopes retained (1-30).", "required": False, "default": 12},
    ],
}
