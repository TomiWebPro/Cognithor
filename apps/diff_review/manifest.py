MANIFEST = {
    "app_id": "diff_review",
    "name": "Diff Review",
    "description": (
        "Read-only heuristic pre-commit reviewer: parse a unified diff, scan "
        "added lines for debug prints, bare excepts, TODOs, commented code, "
        "eval/exec/shell calls and public-signature changes without tests; emit "
        "capped findings, a ready flag and a focus hint. Path-guarded, stdlib, "
        "no execution/no writes."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔍",
    "parameters": [
        {
            "name": "op",
            "type": "string",
            "description": "review|clear (default review).",
            "required": False,
            "default": "review",
            "enum": ["review", "clear"],
        },
        {
            "name": "text",
            "type": "string",
            "description": "Unified diff text (primary offline path).",
            "required": False,
        },
        {
            "name": "path",
            "type": "string",
            "description": "Path-guarded file containing a unified diff (e.g. saved text_diff output).",
            "required": False,
        },
        {
            "name": "working_dir",
            "type": "string",
            "description": "Base dir for relative `path` (default runner working_dir).",
            "required": False,
            "default": "",
        },
        {
            "name": "fail_on",
            "type": "list",
            "description": "Rule ids/severities that force ready=false; default ['high'].",
            "required": False,
        },
        {
            "name": "ignore_rules",
            "type": "list",
            "description": "Rule ids to skip (e.g. ['todo','debug']).",
            "required": False,
        },
        {
            "name": "max_files",
            "type": "integer",
            "description": "Max diff files parsed (1-100).",
            "required": False,
            "default": 40,
        },
        {
            "name": "max_findings",
            "type": "integer",
            "description": "Max findings emitted (1-100).",
            "required": False,
            "default": 40,
        },
        {
            "name": "max_lines",
            "type": "integer",
            "description": "Max diff lines parsed (1-5000).",
            "required": False,
            "default": 1500,
        },
        {
            "name": "max_chars",
            "type": "integer",
            "description": "Per snippet/reason char cap (max 1000).",
            "required": False,
            "default": 300,
        },
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a review completed (findings or clean are both success).", "required": True},
        {"name": "ready", "type": "boolean", "description": "True when no finding matches fail_on (clean enough to commit).", "required": False},
        {"name": "findings", "type": "list", "description": "Capped [{path, line, rule, severity, reason, snippet}] rows.", "required": False},
        {"name": "by_severity", "type": "object", "description": "Counts per severity (high/medium/low).", "required": False},
        {"name": "finding_count", "type": "integer", "description": "Number of findings emitted.", "required": False},
        {"name": "files", "type": "list", "description": "Capped changed-file paths parsed from the diff.", "required": False},
        {"name": "test_touched", "type": "boolean", "description": "True when a test file appears in the diff.", "required": False},
        {"name": "focus_hint", "type": "string", "description": "Ready-to-paste read_from_file/code_grep params for the top finding.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/lines/findings/text were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty/no-diff input, path-guard denial or malformed input.", "required": False},
    ],
    "config_schema": [
        {"name": "max_findings", "type": "integer", "label": "Max Findings", "description": "Maximum findings emitted (1-100).", "required": False, "default": 40},
        {"name": "max_lines", "type": "integer", "label": "Max Lines", "description": "Maximum diff lines parsed (1-5000).", "required": False, "default": 1500},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per snippet/reason char cap (max 1000).", "required": False, "default": 300},
    ],
}
