MANIFEST = {
    "app_id": "patch_apply",
    "name": "Patch Apply",
    "description": (
        "Apply a reviewed unified diff (e.g. text_diff/git diff output) back to "
        "path-guarded working-dir files: parse a/b hunks, match context, "
        "dry-run by default, confirm gate + caps for real writes, re-diff hint "
        "for verification. No shell, no network, no code execution."
    ),
    "version": "1.0.0",
    "author": "fs",
    "icon": "🩹",
    "parameters": [
        {"name": "diff", "type": "string", "description": "Unified diff text to apply (from text_diff/git diff).", "required": False, "default": ""},
        {"name": "dry_run", "type": "boolean", "description": "Preview hunks without writing (default true).", "required": False, "default": True},
        {"name": "confirm", "type": "boolean", "description": "Must be true to perform real writes.", "required": False, "default": False},
        {"name": "working_dir", "type": "string", "description": "Base dir for a/b paths (falls back to config working_dir, then '.').", "required": False, "default": ""},
        {"name": "strip_prefix", "type": "integer", "description": "Path components to strip from diff a/b headers (default 1).", "required": False, "default": 1},
        {"name": "max_files", "type": "integer", "description": "Max files touched (cap 20).", "required": False, "default": 5},
        {"name": "max_hunks", "type": "integer", "description": "Max hunks per run (cap 100).", "required": False, "default": 40},
        {"name": "max_file_bytes", "type": "integer", "description": "Skip files larger than this (cap 512000).", "required": False, "default": 200000},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the patch parsed and all hunks matched (dry-run counts).", "required": True},
        {"name": "dry_run", "type": "boolean", "description": "Whether this was a preview (no writes).", "required": False},
        {"name": "would_apply", "type": "boolean", "description": "True when dry_run found a clean, applicable patch.", "required": False},
        {"name": "changed", "type": "list", "description": "Capped [{path, hunks, lines_added, lines_removed}] per file.", "required": False},
        {"name": "hunks_applied", "type": "integer", "description": "Hunks matched/applied.", "required": False},
        {"name": "hunks_failed", "type": "integer", "description": "Hunks that failed context matching.", "required": False},
        {"name": "failed_files", "type": "list", "description": "Paths whose hunks failed or were blocked.", "required": False},
        {"name": "written", "type": "boolean", "description": "True only when real writes were performed.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "Whether files/hunks/bytes were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on invalid diff, path-guard denial or missing confirm.", "required": False},
    ],
    "config_schema": [
        {"name": "working_dir", "type": "string", "label": "Working Directory", "description": "Default base dir for relative diff paths.", "required": False, "default": "."},
        {"name": "allowed_roots", "type": "string", "label": "Allowed Roots", "description": "Comma-separated roots paths must stay inside (workspace + temp by default).", "required": False, "default": ""},
    ],
    "requires_confirmation": True,
}
