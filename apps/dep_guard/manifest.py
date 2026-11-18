"""Manifest for the dep_guard app (dev department)."""

MANIFEST = {
    "app_id": "dep_guard",
    "name": "Dep Guard",
    "description": (
        "Read-only AST import-policy and cycle guard for the coding loop: "
        "classify imports under the extension-only rule (stdlib + "
        "core.app.app_manager + apps._lib allowed; app-to-app, core-to-apps "
        "and apps-to-core-internals flagged), detect import cycles, emit "
        "violations/cycles with read_from_file focus hints. Stdlib, no execution."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🛡️",
    "parameters": [
        {"name": "paths", "type": "string", "description": "Comma-separated path/glob list of .py files under the working root (default '*.py,apps/**/*.py,core/**/*.py').", "required": False, "default": "*.py,apps/**/*.py,core/**/*.py"},
        {"name": "app_roots", "type": "string", "description": "Comma-separated module prefixes that are apps (default 'apps').", "required": False, "default": "apps"},
        {"name": "allow_imports", "type": "string", "description": "Comma-separated extra allowed module prefixes (default 'core.app.app_manager,apps._lib').", "required": False, "default": "core.app.app_manager,apps._lib"},
        {"name": "include_stdlib", "type": "boolean", "description": "Include stdlib/third-party imports in the scanned import count (default false).", "required": False, "default": False},
        {"name": "max_files", "type": "integer", "description": "Max files parsed (1-300).", "required": False, "default": 120},
        {"name": "max_imports", "type": "integer", "description": "Max imports retained (1-1000).", "required": False, "default": 400},
        {"name": "max_violations", "type": "integer", "description": "Max violation rows emitted (1-100).", "required": False, "default": 30},
        {"name": "max_cycles", "type": "integer", "description": "Max cycle rows emitted (1-50).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "description": "Per reason/hint char cap (1-1000).", "required": False, "default": 200},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when files were parsed (findings are a valid result).", "required": True},
        {"name": "files_parsed", "type": "integer", "description": "Files successfully parsed.", "required": False},
        {"name": "import_count", "type": "integer", "description": "Imports counted (filtered by include_stdlib).", "required": False},
        {"name": "violation_count", "type": "integer", "description": "Policy violations found.", "required": False},
        {"name": "cycle_count", "type": "integer", "description": "Import cycles found within the scanned set.", "required": False},
        {"name": "clean", "type": "boolean", "description": "True when no violations and no cycles.", "required": False},
        {"name": "violations", "type": "list", "description": "Capped [{file, line, module, rule, reason}] rows; rule in app_to_app|core_to_apps|apps_core_internal.", "required": False},
        {"name": "cycles", "type": "list", "description": "Capped [{modules, edge_count, reason}] rows for detected cycles.", "required": False},
        {"name": "issues", "type": "list", "description": "Capped [{file, reason}] rows (syntax errors, skipped binaries, path denials).", "required": False},
        {"name": "focus_hint", "type": "string", "description": "Ready-to-paste read_from_file params for the top violation/cycle (empty when clean).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/imports/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on no files, bad globs or path-guard denial.", "required": False},
    ],
    "config_schema": [
        {"name": "app_roots", "type": "string", "label": "App Roots", "description": "Module prefixes that are apps (default 'apps').", "required": False, "default": "apps"},
        {"name": "allow_imports", "type": "string", "label": "Allowed Imports", "description": "Extra allowed module prefixes.", "required": False, "default": "core.app.app_manager,apps._lib"},
        {"name": "max_files", "type": "integer", "label": "Max Files", "description": "Maximum files parsed (1-300).", "required": False, "default": 120},
        {"name": "max_violations", "type": "integer", "label": "Max Violations", "description": "Maximum violation rows (1-100).", "required": False, "default": 30},
    ],
}
