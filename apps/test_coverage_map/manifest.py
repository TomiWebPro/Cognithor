MANIFEST = {
    "app_id": "test_coverage_map",
    "name": "Test Coverage Map",
    "description": (
        "Read-only AST test-coverage mapper for the coding loop: join public "
        "source symbols to symbol references in test files, emit coverage_pct, "
        "untested symbols, orphan tests and a ready-to-paste test_scaffold "
        "params sketch. Offline, stdlib, no execution, no writes."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📊",
    "parameters": [
        {"name": "source_paths", "type": "string", "description": "Comma-separated path/glob list of source .py files under the working root (default '*.py').", "required": False, "default": "*.py"},
        {"name": "test_paths", "type": "string", "description": "Comma-separated path/glob list of test .py files (default 'test_*.py,tests/**/*.py').", "required": False, "default": "test_*.py,tests/**/*.py"},
        {"name": "include_private", "type": "boolean", "description": "Include _-prefixed symbols (default false).", "required": False, "default": False},
        {"name": "min_import_refs", "type": "integer", "description": "Count an import-only name reference as coverage (0=no, 1=yes, default 1).", "required": False, "default": 1},
        {"name": "max_files", "type": "integer", "description": "Max files parsed (1-200).", "required": False, "default": 60},
        {"name": "max_symbols", "type": "integer", "description": "Max source symbols retained (1-200).", "required": False, "default": 40},
        {"name": "max_rows", "type": "integer", "description": "Max rows per list output (1-100).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per sketch/reason char cap (1-1000).", "required": False, "default": 200},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when source+test files were parsed (an all-untested result is valid).", "required": True},
        {"name": "source_files", "type": "integer", "description": "Source files parsed.", "required": False},
        {"name": "test_files", "type": "integer", "description": "Test files parsed.", "required": False},
        {"name": "symbol_count", "type": "integer", "description": "Public symbols collected.", "required": False},
        {"name": "covered_count", "type": "integer", "description": "Symbols referenced by at least one test.", "required": False},
        {"name": "untested_count", "type": "integer", "description": "Symbols with no test reference.", "required": False},
        {"name": "coverage_pct", "type": "integer", "description": "Rounded 0-100 covered/symbol ratio.", "required": False},
        {"name": "untested", "type": "list", "description": "Capped [{symbol, qualname, file, line, signature, reason}] rows, symbol file order.", "required": False},
        {"name": "covered", "type": "list", "description": "Capped [{symbol, file, line, referenced_by}] rows.", "required": False},
        {"name": "orphan_tests", "type": "list", "description": "Capped [{file, test, reason}] rows for tests referencing no known symbol.", "required": False},
        {"name": "issues", "type": "list", "description": "Capped [{file, reason}] rows (syntax errors, skipped binaries, no tests found).", "required": False},
        {"name": "scaffold_params", "type": "dict", "description": "Ready-to-paste test_scaffold params {code_json, framework, case_kinds} for top untested symbols.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/symbols/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on no source files, bad globs or path-guard denial.", "required": False},
    ],
    "config_schema": [
        {"name": "working_dir", "type": "string", "label": "Working Directory", "description": "Default path root; relative source/test patterns resolve against it.", "required": False, "default": "."},
        {"name": "max_files", "type": "integer", "label": "Max Files", "description": "Maximum files parsed (1-200).", "required": False, "default": 60},
        {"name": "max_symbols", "type": "integer", "label": "Max Symbols", "description": "Maximum symbols retained (1-200).", "required": False, "default": 40},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum rows per list output (1-100).", "required": False, "default": 20},
        {"name": "include_private", "type": "boolean", "label": "Include Private", "description": "Include _-prefixed symbols.", "required": False, "default": False},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per signature/reason/sketch char cap (1-1000).", "required": False, "default": 200},
    ],
}
