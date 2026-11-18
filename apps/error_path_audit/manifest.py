MANIFEST = {
    "app_id": "error_path_audit",
    "name": "Error Path Audit",
    "description": (
        "Read-only AST error-path coverage auditor for the coding loop: parse "
        "path-guarded source+test .py files (no execution), join each function's "
        "raise/except/finally branches to exception-exercising tests, emit capped "
        "rows, untested_error_paths, counts and a ready-to-paste test_scaffold "
        "raises-case sketch. Guarded reads only; no writes, no network."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "⚠️",
    "parameters": [
        {"name": "op", "type": "string", "description": "audit|clear (default audit).", "required": False, "default": "audit", "enum": ["audit", "clear"]},
        {"name": "source_paths", "type": "string", "description": "Comma-separated path/glob list of source .py files under the working root (default '*.py').", "required": False, "default": "*.py"},
        {"name": "test_paths", "type": "string", "description": "Comma-separated path/glob list of test .py files (default 'test_*.py,tests/**/*.py').", "required": False, "default": "test_*.py,tests/**/*.py"},
        {"name": "framework", "type": "string", "description": "pytest|unittest|auto (default auto = detect from test text).", "required": False, "default": "auto", "enum": ["pytest", "unittest", "auto"]},
        {"name": "include_private", "type": "boolean", "description": "Include _-prefixed symbols (default false).", "required": False, "default": False},
        {"name": "max_files", "type": "integer", "description": "Max files parsed (1-200).", "required": False, "default": 60},
        {"name": "max_symbols", "type": "integer", "description": "Max source functions retained (1-200).", "required": False, "default": 40},
        {"name": "max_rows", "type": "integer", "description": "Max rows per list output (1-100).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per reason/sketch char cap (1-1000).", "required": False, "default": 200},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when source+test files were parsed (an all-untested result is valid).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "source_files", "type": "integer", "description": "Source files parsed.", "required": False},
        {"name": "test_files", "type": "integer", "description": "Test files parsed.", "required": False},
        {"name": "symbol_count", "type": "integer", "description": "Functions with at least one error construct.", "required": False},
        {"name": "error_path_count", "type": "integer", "description": "Total raise/except/finally constructs found.", "required": False},
        {"name": "covered_count", "type": "integer", "description": "Functions whose error paths have an exception-exercising test.", "required": False},
        {"name": "untested_count", "type": "integer", "description": "Functions with error paths and no exception-exercising test.", "required": False},
        {"name": "untested_error_paths", "type": "integer", "description": "Alias of untested_count (the actionable gap count).", "required": False},
        {"name": "coverage_pct", "type": "integer", "description": "Rounded 0-100 covered/symbol ratio.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{file, symbol, line, error_kinds, covered, evidence}] rows.", "required": False},
        {"name": "issues", "type": "list", "description": "Capped [{file, reason}] rows (syntax errors, skipped binaries, no tests found).", "required": False},
        {"name": "scaffold_params", "type": "dict", "description": "Ready-to-paste test_scaffold params {code_json, framework, case_kinds:['raises']} for top uncovered symbols.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/symbols/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on no source files, bad globs or path-guard denial.", "required": False},
    ],
    "config_schema": [
        {"name": "working_dir", "type": "string", "label": "Working Directory", "description": "Default path root; relative patterns resolve against it.", "required": False, "default": "."},
        {"name": "max_files", "type": "integer", "label": "Max Files", "description": "Maximum files parsed (1-200).", "required": False, "default": 60},
        {"name": "max_symbols", "type": "integer", "label": "Max Symbols", "description": "Maximum functions retained (1-200).", "required": False, "default": 40},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum rows per list output (1-100).", "required": False, "default": 20},
        {"name": "include_private", "type": "boolean", "label": "Include Private", "description": "Include _-prefixed symbols.", "required": False, "default": False},
    ],
}
