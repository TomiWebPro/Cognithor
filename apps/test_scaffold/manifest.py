MANIFEST = {
    "app_id": "test_scaffold",
    "name": "Test Scaffold",
    "description": (
        "Read-only deterministic test-skeleton generator for the coding loop: "
        "from a code_outline symbol list or a single signature, emit bounded "
        "inert pytest/unittest test code with placeholders, a case list and a "
        "ready-to-paste write_to_file params sketch. Never writes or executes. "
        "Offline, stdlib, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧪",
    "parameters": [
        {"name": "op", "type": "string", "description": "scaffold|clear (default scaffold).", "required": False, "default": "scaffold", "enum": ["scaffold", "clear"]},
        {"name": "code_json", "type": "string", "description": "JSON list of symbols {name, signature?, params?, kind?, file?, line?} (code_outline shape).", "required": False},
        {"name": "symbol", "type": "string", "description": "Single function name when code_json is omitted.", "required": False, "default": ""},
        {"name": "signature", "type": "string", "description": "Single signature string (e.g. 'def f(a, b=2)') when code_json is omitted.", "required": False, "default": ""},
        {"name": "framework", "type": "string", "description": "pytest|unittest (default pytest).", "required": False, "default": "pytest", "enum": ["pytest", "unittest"]},
        {"name": "cases", "type": "list", "description": "Case kinds to emit: happy|none_empty|boundary|raises (default all four).", "required": False, "default": ["happy", "none_empty", "boundary", "raises"]},
        {"name": "class_name", "type": "string", "description": "Optional unittest test class name (default Test<Symbol>).", "required": False, "default": ""},
        {"name": "max_symbols", "type": "integer", "description": "Max symbols scaffolded (1-20).", "required": False, "default": 10},
        {"name": "max_cases", "type": "integer", "description": "Max cases emitted (1-80).", "required": False, "default": 40},
        {"name": "max_chars", "type": "integer", "description": "Per test-code char cap (max 2000).", "required": False, "default": 800},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a scaffold pass completed.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "framework", "type": "string", "description": "Framework used.", "required": False},
        {"name": "symbol_count", "type": "integer", "description": "Symbols scaffolded.", "required": False},
        {"name": "case_count", "type": "integer", "description": "Cases emitted.", "required": False},
        {"name": "cases", "type": "list", "description": "Capped [{symbol, case, code}] case rows.", "required": False},
        {"name": "test_code", "type": "string", "description": "Bounded, inert test code with TODO placeholders.", "required": False},
        {"name": "coverage_hint", "type": "string", "description": "Which case kinds were emitted / skipped and why.", "required": False},
        {"name": "write_params", "type": "string", "description": "Ready-to-paste write_to_file params sketch {path, content} carrying test_code.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when symbols/cases/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty input, malformed code_json, missing name or bad framework/cases.", "required": False},
    ],
    "config_schema": [
        {"name": "max_symbols", "type": "integer", "label": "Max Symbols", "description": "Maximum symbols scaffolded (1-20).", "required": False, "default": 10},
        {"name": "max_cases", "type": "integer", "label": "Max Cases", "description": "Maximum cases emitted (1-80).", "required": False, "default": 40},
        {"name": "framework", "type": "string", "label": "Framework", "description": "pytest or unittest.", "required": False, "default": "pytest"},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per generated case-body char cap (1-2000).", "required": False, "default": 800},
    ],
}
