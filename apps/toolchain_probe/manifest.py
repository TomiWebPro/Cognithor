MANIFEST = {
    "app_id": "toolchain_probe",
    "name": "Toolchain Probe",
    "description": (
        "Read-only project toolchain discoverer for the coding loop: scan "
        "path-guarded config files (or inline configs_json) for canonical "
        "test/lint/typecheck/build commands, emit a per-task command map with "
        "source and confidence, an unknown gap list and ready-to-paste terminal "
        "/ change_scorecard / test_selector params. Path-guarded, stdlib, no "
        "execution."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧭",
    "parameters": [
        {"name": "op", "type": "string", "description": "probe|list|clear (default probe). probe scans and reports; list re-reads the last report.", "required": False, "default": "probe", "enum": ["probe", "list", "clear"]},
        {"name": "working_dir", "type": "string", "description": "Path-guarded project root to scan (default agent working dir). Reads are guarded by apps._lib.path_guard.", "required": False},
        {"name": "configs_json", "type": "string", "description": "Offline path: JSON list of {path,text} config-file contents to scan instead of disk (no I/O).", "required": False, "default": "[]"},
        {"name": "tasks", "type": "string", "description": "Comma list of tasks to discover: test,lint,typecheck,build (default all four).", "required": False, "default": "test,lint,typecheck,build"},
        {"name": "max_files", "type": "integer", "description": "Max config files scanned (1-40, default 20).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per-command/reason char cap (1-400, default 200).", "required": False, "default": 200},
        {"name": "max_unknown", "type": "integer", "description": "Max unknown-task gap rows (1-10, default 4).", "required": False, "default": 4},
        {"name": "include_convention", "type": "boolean", "description": "When no config declares a task, emit a low-confidence convention hint (pytest for test) rather than unknown (default true).", "required": False, "default": True},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op completed (unknown tasks are a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "working_dir", "type": "string", "description": "Directory probed (sanitized).", "required": False},
        {"name": "files_scanned", "type": "list", "description": "Capped {path,found} rows of config files inspected.", "required": False},
        {"name": "commands", "type": "object", "description": "Map task -> {command,source,confidence,reason,source_path} for discovered tasks.", "required": False},
        {"name": "primary", "type": "string", "description": "Highest-confidence discovered command (test first, then lint, typecheck, build), or empty.", "required": False},
        {"name": "unknown", "type": "list", "description": "Capped [{task,reason,convention_hint}] rows for tasks with no declared command.", "required": False},
        {"name": "run_hint", "type": "string", "description": "Ready-to-paste terminal params carrying the discovered command + a confirm=true reminder (never pre-confirmed).", "required": False},
        {"name": "scorecard_hint", "type": "string", "description": "Ready-to-paste change_scorecard results JSON with discovered command names as evidence.", "required": False},
        {"name": "selector_hint", "type": "string", "description": "Ready-to-paste test_selector params so selected test paths append to the discovered test command.", "required": False},
        {"name": "clean", "type": "boolean", "description": "True when every requested task has a declared (not convention-only) command.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/tasks/rows/chars were capped.", "required": False},
        {"name": "denied_paths", "type": "list", "description": "Capped path-guard denials (never silently skipped).", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed configs_json, bad op/tasks/caps, unreadable directory.", "required": False},
    ],
    "config_schema": [
        {"name": "max_files", "type": "integer", "label": "Max Files", "description": "Max config files scanned (1-40).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per command/reason char cap (1-400).", "required": False, "default": 200},
        {"name": "include_convention", "type": "boolean", "label": "Convention Hints", "description": "Emit low-confidence convention hints for undeclared tasks.", "required": False, "default": True},
        {"name": "working_dir", "type": "string", "label": "Working Dir", "description": "Default project root; relative patterns resolve against it.", "required": False, "default": ""},
        {"name": "tasks", "type": "string", "label": "Tasks", "description": "Default comma-separated tasks probed (test,lint,typecheck,build).", "required": False, "default": "test,lint,typecheck,build"},
        {"name": "max_unknown", "type": "integer", "label": "Max Unknown", "description": "Max unknown-manager rows emitted (1-10).", "required": False, "default": 4},
    ],
}
