"""Manifest for the dead_symbol_scan app (dev department)."""

MANIFEST = {
    "app_id": "dead_symbol_scan",
    "name": "Dead Symbol Scan",
    "description": (
        "Read-only AST dead-symbol detector for the coding loop: parse "
        "path-guarded .py files (no execution), find defined functions/classes/"
        "methods with zero whole-tree references, flag public/entry/decorated "
        "roots as kept, and emit capped rows with risk plus ready-to-paste "
        "read/impact params. Stdlib, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧹",
    "parameters": [
        {"name": "op", "type": "string", "description": "scan|list|clear (default scan). scan is stateless; list/clear inspect the last result held in the tab.", "required": False, "default": "scan", "enum": ["scan", "list", "clear"]},
        {"name": "paths", "type": "string", "description": "JSON list of working-dir-relative paths to scan (default ['apps']).", "required": False, "default": "[\"apps\"]"},
        {"name": "entry_names", "type": "string", "description": "Comma-separated extra symbol names treated as roots/live (e.g. main,execute).", "required": False, "default": "main,execute,generate_interface,setup,teardown"},
        {"name": "include_tests", "type": "boolean", "description": "Include test files in the reference universe (default true).", "required": False, "default": True},
        {"name": "string_refs", "type": "boolean", "description": "Count string literals equal to a symbol name as references (__all__/getattr; default true).", "required": False, "default": True},
        {"name": "max_files", "type": "integer", "description": "Max .py files parsed (1-500, default 200).", "required": False, "default": 200},
        {"name": "max_symbols", "type": "integer", "description": "Max dead rows emitted (1-100, default 40).", "required": False, "default": 40},
        {"name": "max_chars", "type": "integer", "description": "Per path/name/reason char cap (1-1000, default 260).", "required": False, "default": 260},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the scan completed (dead code found is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "files_scanned", "type": "integer", "description": "Files parsed successfully.", "required": False},
        {"name": "definitions", "type": "integer", "description": "Definitions found.", "required": False},
        {"name": "symbol_count", "type": "integer", "description": "Unreferenced symbols found (before the return cap).", "required": False},
        {"name": "dead", "type": "list", "description": "Capped [{file, line, kind, name, qualname, refs, risk, reason, focus_params}] rows.", "required": False},
        {"name": "kept", "type": "list", "description": "Capped [{name, reason}] rows for rooted symbols excluded from dead.", "required": False},
        {"name": "public_count", "type": "integer", "description": "Dead rows with risk=high (public/exported-looking).", "required": False},
        {"name": "safe_delete", "type": "boolean", "description": "Advisory: true only when no dead row is high risk and all have refs=0.", "required": False},
        {"name": "focus_params", "type": "dict", "description": "Ready-to-paste read_from_file params for the first capped dead row (empty when none).", "required": False},
        {"name": "impact_params", "type": "dict", "description": "Ready-to-paste change_impact params {target:<name>, path:<file>} for the top candidate.", "required": False},
        {"name": "skipped", "type": "list", "description": "Capped [{path, reason}] rows for unreadable/SyntaxError/oversize files.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/symbols/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed paths JSON, a path-guard denial or an invalid cap.", "required": False},
    ],
    "config_schema": [
        {"name": "include_tests", "type": "boolean", "label": "Include Tests", "description": "Count test files as references (default true).", "required": False, "default": True},
        {"name": "string_refs", "type": "boolean", "label": "String Refs", "description": "Count string-literal name mentions as references (default true).", "required": False, "default": True},
        {"name": "max_files", "type": "integer", "label": "Max Files", "description": "Maximum .py files parsed (1-500).", "required": False, "default": 200},
        {"name": "max_symbols", "type": "integer", "label": "Max Symbols", "description": "Maximum dead rows emitted (1-100).", "required": False, "default": 40},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per path/name char cap (1-1000).", "required": False, "default": 260},
    ],
}
