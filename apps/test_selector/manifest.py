MANIFEST = {
    "app_id": "test_selector",
    "name": "Test Selector",
    "description": (
        "Read-only change-to-test mapper: map changed source paths to candidate "
        "test files by naming convention, placement and import references; emit "
        "capped rows with reasons, a ready-to-paste test command and an "
        "unmapped-sources list. Path-guarded, stdlib-only, no execution."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧪",
    "parameters": [
        {"name": "op", "type": "string", "description": "map|scan|clear (default map).", "required": False, "default": "map", "enum": ["map", "scan", "clear"]},
        {"name": "paths", "type": "list", "description": "Changed source paths (relative to working_dir), e.g. git diff --name-only output.", "required": False},
        {"name": "working_dir", "type": "string", "description": "Path-guarded base dir to scan (default runner working_dir).", "required": False, "default": ""},
        {"name": "patterns", "type": "list", "description": "Test filename patterns; default ['test_*.py', '*_test.py'].", "required": False},
        {"name": "import_hints", "type": "boolean", "description": "Read candidate tests and match import/module-stem references (default true).", "required": False, "default": True},
        {"name": "max_files", "type": "integer", "description": "Max files scanned (1-500).", "required": False, "default": 200},
        {"name": "max_tests_per_source", "type": "integer", "description": "Max candidate tests per changed source (1-20).", "required": False, "default": 8},
        {"name": "max_chars", "type": "integer", "description": "Per path/command char cap (max 2000).", "required": False, "default": 600},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a scan/mapping completed (unmapped sources still success).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "tests", "type": "list", "description": "Capped [{path, reasons, sources}] candidate test rows.", "required": False},
        {"name": "test_paths", "type": "list", "description": "Capped deduplicated test paths, ready to paste.", "required": False},
        {"name": "command_hint", "type": "string", "description": "Capped ready-to-paste command, e.g. 'python -m pytest -q <paths>'.", "required": False},
        {"name": "unmapped_sources", "type": "list", "description": "Changed sources with no candidate test.", "required": False},
        {"name": "source_count", "type": "integer", "description": "Number of changed sources considered.", "required": False},
        {"name": "test_count", "type": "integer", "description": "Number of candidate tests found.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/tests/paths were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty paths, path-guard denial or scan failure.", "required": False},
    ],
    "config_schema": [
        {"name": "working_dir", "type": "string", "label": "Working Directory", "description": "Default path root; relative paths resolve against it.", "required": False, "default": ""},
        {"name": "max_files", "type": "integer", "label": "Max Files", "description": "Maximum files scanned (1-500).", "required": False, "default": 200},
        {"name": "max_tests_per_source", "type": "integer", "label": "Max Tests Per Source", "description": "Maximum candidate tests per source (1-20).", "required": False, "default": 8},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per path/command char cap (max 2000).", "required": False, "default": 600},
    ],
}
