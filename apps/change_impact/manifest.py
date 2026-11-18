MANIFEST = {
    "app_id": "change_impact",
    "name": "Change Impact",
    "description": (
        "Read-only pre-edit blast-radius briefing for the coding loop: find a "
        "symbol's definition and current signature via AST, then emit capped "
        "callers, importers and tests, a risk verdict, a ready-to-paste "
        "call_site_audit sketch and a read_from_file focus hint. Stdlib, no execution."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "💥",
    "parameters": [
        {"name": "target", "type": "string", "description": "Function/class name (or dotted module path when kind=module).", "required": False, "default": ""},
        {"name": "kind", "type": "string", "description": "symbol|module (default symbol).", "required": False, "default": "symbol", "enum": ["symbol", "module"]},
        {"name": "paths", "type": "string", "description": "Comma-separated relative file/glob paths under the working root (default whole working_dir).", "required": False, "default": ""},
        {"name": "working_dir", "type": "string", "description": "Base dir for relative paths (default runner working_dir).", "required": False, "default": ""},
        {"name": "file_glob", "type": "string", "description": "Filename glob for scanned files (default *.py).", "required": False, "default": "*.py"},
        {"name": "exclude_dirs", "type": "string", "description": "Comma-separated dir names skipped while walking (default .git,__pycache__,venv).", "required": False, "default": ".git,__pycache__,venv,.venv,node_modules"},
        {"name": "include_tests", "type": "boolean", "description": "Scan test_*.py / *_test.py / tests/ files for references (default true).", "required": False, "default": True},
        {"name": "max_files", "type": "integer", "description": "Max files parsed (1-200).", "required": False, "default": 100},
        {"name": "max_refs", "type": "integer", "description": "Max caller/reference rows (1-100).", "required": False, "default": 40},
        {"name": "max_importers", "type": "integer", "description": "Max importer rows (1-100).", "required": False, "default": 30},
        {"name": "max_tests", "type": "integer", "description": "Max test reference rows (1-100).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "description": "Per snippet/sketch char cap (1-1000).", "required": False, "default": 220},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when files were parsed and the target was located (not found is a valid result).", "required": True},
        {"name": "target", "type": "string", "description": "Target as resolved.", "required": False},
        {"name": "files_parsed", "type": "integer", "description": "Files parsed.", "required": False},
        {"name": "definition", "type": "dict", "description": "{file, line, kind, signature} of the found definition (empty when not found).", "required": False},
        {"name": "ref_count", "type": "integer", "description": "Call/reference rows found (capped).", "required": False},
        {"name": "importer_count", "type": "integer", "description": "Importing modules found (capped).", "required": False},
        {"name": "test_count", "type": "integer", "description": "Test files referencing the target (capped).", "required": False},
        {"name": "risk", "type": "string", "description": "high|medium|low — blast-radius verdict.", "required": False},
        {"name": "risk_reason", "type": "string", "description": "Short human-readable reason for the risk verdict.", "required": False},
        {"name": "refs", "type": "list", "description": "Capped [{file, line, kind, snippet}] rows; kind in call|reference.", "required": False},
        {"name": "importers", "type": "list", "description": "Capped [{file, module, line}] rows for modules importing the target module.", "required": False},
        {"name": "tests", "type": "list", "description": "Capped [{file, line, name}] rows for test references.", "required": False},
        {"name": "audit_params", "type": "dict", "description": "Ready-to-paste call_site_audit params {func, required_pos, optional_pos, keywords, required_keywords, module} using the CURRENT signature (empty when not found).", "required": False},
        {"name": "focus_hint", "type": "dict", "description": "Ready-to-paste read_from_file params for the definition file (empty when not found).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty target, path-guard denial or no files.", "required": False},
    ],
    "config_schema": [
        {"name": "include_tests", "type": "boolean", "label": "Include Tests", "description": "Scan test files for references (default true).", "required": False, "default": True},
        {"name": "max_files", "type": "integer", "label": "Max Files", "description": "Maximum files parsed (1-200).", "required": False, "default": 100},
        {"name": "max_refs", "type": "integer", "label": "Max Refs", "description": "Maximum caller/reference rows (1-100).", "required": False, "default": 40},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per snippet char cap (max 1000).", "required": False, "default": 220},
    ],
}
