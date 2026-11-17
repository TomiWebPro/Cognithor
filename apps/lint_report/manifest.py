MANIFEST = {
    "app_id": "lint_report",
    "name": "Lint Report",
    "description": (
        "Read-only linter/static-analysis log parser: normalize capped raw "
        "output (explicit text or a path-guarded file) into {file, line, col, "
        "code, severity, message} findings grouped by severity with counts, an "
        "ok flag, distinct files and a ready-to-paste focus hint. No execution."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧹",
    "parameters": [
        {"name": "op", "type": "string", "description": "parse|clear (default parse).", "required": False, "default": "parse", "enum": ["parse", "clear"]},
        {"name": "text", "type": "string", "description": "Raw linter output (explicit/offline path).", "required": False},
        {"name": "path", "type": "string", "description": "Path-guarded log file to read (relative to working_dir).", "required": False},
        {"name": "working_dir", "type": "string", "description": "Path-guarded base dir for path (default runner working_dir).", "required": False, "default": ""},
        {"name": "format", "type": "string", "description": "auto|ruff|flake8|mypy|pylint|generic parser hint (default auto).", "required": False, "default": "auto", "enum": ["auto", "ruff", "flake8", "mypy", "pylint", "generic"]},
        {"name": "fail_on", "type": "list", "description": "Severities that make ok=false (default ['error']).", "required": False, "default": ["error"]},
        {"name": "max_findings", "type": "integer", "description": "Max findings returned (1-200).", "required": False, "default": 60},
        {"name": "max_files", "type": "integer", "description": "Max distinct files listed (1-100).", "required": False, "default": 40},
        {"name": "max_lines", "type": "integer", "description": "Max raw log lines scanned (1-2000).", "required": False, "default": 400},
        {"name": "max_chars", "type": "integer", "description": "Per log/message/path char cap (max 4000).", "required": False, "default": 600},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a parse completed (findings present still success).", "required": True},
        {"name": "ok", "type": "boolean", "description": "True when no finding has a severity in fail_on.", "required": False},
        {"name": "findings", "type": "list", "description": "Capped [{file, line, col, code, severity, message}] rows, sorted by severity then file/line.", "required": False},
        {"name": "total", "type": "integer", "description": "Total findings parsed (before cap).", "required": False},
        {"name": "by_severity", "type": "object", "description": "Counts per severity, e.g. {error: 2, warning: 1, info: 0}.", "required": False},
        {"name": "files", "type": "list", "description": "Capped distinct file paths with findings.", "required": False},
        {"name": "top_hint", "type": "string", "description": "Ready-to-paste read_from_file/code_grep params for the top finding.", "required": False},
        {"name": "format_used", "type": "string", "description": "Format actually parsed (auto-detected when format=auto).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when lines/findings/files/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty input, path-guard denial or unreadable file.", "required": False},
    ],
    "config_schema": [
        {"name": "max_findings", "type": "integer", "label": "Max Findings", "description": "Maximum findings returned (1-200).", "required": False, "default": 60},
        {"name": "max_files", "type": "integer", "label": "Max Files", "description": "Maximum distinct files listed (1-100).", "required": False, "default": 40},
        {"name": "max_lines", "type": "integer", "label": "Max Lines", "description": "Maximum raw log lines scanned (1-2000).", "required": False, "default": 400},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per log/message/path char cap (max 4000).", "required": False, "default": 600},
    ],
}
