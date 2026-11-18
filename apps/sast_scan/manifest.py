"""Manifest for the sast_scan app (dev department)."""

MANIFEST = {
    "app_id": "sast_scan",
    "name": "Static Security Audit",
    "description": (
        "Read-only AST static security auditor for the coding loop: parse (never "
        "execute) path-guarded .py files or inline sources, run fixed detectors "
        "for eval/exec, shell=True, unsafe deserialize, SQL string building, "
        "weak crypto, broad-except-pass, assert validation, hardcoded paths, "
        "unbounded network and dynamic import, and emit capped findings, severity "
        "counts, a safe flag and ready-to-paste read_from_file / change_impact "
        "/ change_scorecard next actions. Stdlib, tab-state, no execution, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🛡️",
    "parameters": [
        {"name": "op", "type": "string", "description": "audit|list|clear (default audit).", "required": False, "default": "audit", "enum": ["audit", "list", "clear"]},
        {"name": "paths", "type": "string", "description": "JSON list (or comma list) of path-guarded .py paths to scan, relative to working_dir.", "required": False, "default": "[]"},
        {"name": "sources", "type": "string", "description": "Optional JSON list of {name, code} inline sources (offline path, no file reads).", "required": False, "default": "[]"},
        {"name": "working_dir", "type": "string", "description": "Root for relative paths (path-guard scoped). Defaults to agent working_dir.", "required": False, "default": ""},
        {"name": "rules", "type": "string", "description": "JSON list of rule ids to run (default all).", "required": False, "default": "[]"},
        {"name": "severity_floor", "type": "string", "description": "low|medium|high — lowest severity to emit (default low).", "required": False, "default": "low", "enum": ["low", "medium", "high"]},
        {"name": "max_files", "type": "integer", "description": "Max files/sources parsed (1-40).", "required": False, "default": 20},
        {"name": "max_rows", "type": "integer", "description": "Max finding rows emitted (1-60).", "required": False, "default": 25},
        {"name": "max_chars", "type": "integer", "description": "Per reason/snippet char cap (1-300).", "required": False, "default": 200},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when at least one file/source was parsed and a report was emitted.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "files_scanned", "type": "integer", "description": "Files/sources actually parsed.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{file,line,kind,rule,severity,reason,snippet}] rows ranked by severity desc then line asc.", "required": False},
        {"name": "counts", "type": "object", "description": "{high,medium,low} finding counts by severity.", "required": False},
        {"name": "safe", "type": "boolean", "description": "True when no high-severity finding is present.", "required": True},
        {"name": "must_review", "type": "list", "description": "Capped high-severity rule ids that require human review before commit.", "required": False},
        {"name": "focus_hint", "type": "string", "description": "Ready-to-paste read_from_file params at the top finding's file:line.", "required": False},
        {"name": "impact_hint", "type": "string", "description": "Ready-to-paste change_impact params for the function enclosing the top finding.", "required": False},
        {"name": "gate_hint", "type": "string", "description": "Ready-to-paste change_scorecard results JSON carrying sast_scan.safe.", "required": False},
        {"name": "rules_used", "type": "list", "description": "Rule ids actually run (post-subset).", "required": False},
        {"name": "skipped", "type": "list", "description": "Capped [{path,reason}] rows for syntax-error/unreadable/oversize sources.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/bytes/rows/chars were capped or a file window was cropped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty/malformed inputs, bad op/caps/rules/floor, path-guard denial or a parse failure.", "required": False},
    ],
    "config_schema": [
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Max finding rows emitted (1-60).", "required": False, "default": 25},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per reason/snippet cap (1-300).", "required": False, "default": 200},
        {"name": "severity_floor", "type": "string", "label": "Severity Floor", "description": "Lowest severity emitted (low|medium|high).", "required": False, "default": "low"},
    ],
}
