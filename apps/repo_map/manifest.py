MANIFEST = {
    "app_id": "repo_map",
    "name": "Repo Map",
    "description": (
        "Deterministic read-only repository orientation builder for the coding "
        "loop: parse (never execute) a capped path-guarded .py tree or inline "
        "sources, infer per-module roles, entry points, per-dir summaries and a "
        "first-party import layer hint, and emit a compact capped map with "
        "ready-to-paste code_outline / read_from_file / change_impact / "
        "call_site_audit params. Stdlib + path_guard, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🗺️",
    "parameters": [
        {"name": "op", "type": "string", "description": "map|clear (default map). map builds the orientation map; clear resets the stored map.", "required": False, "default": "map", "enum": ["map", "clear"]},
        {"name": "working_dir", "type": "string", "description": "Path-guarded working directory to scan (offline alternative: sources_json). Default '.' (agent cwd).", "required": False, "default": "."},
        {"name": "sources_json", "type": "string", "description": "Offline path: JSON list of {path,text} (already-read source files). When supplied, working_dir is ignored.", "required": False, "default": "[]"},
        {"name": "include_globs", "type": "string", "description": "Comma-separated path globs to include, relative to root (default '*.py').", "required": False, "default": "*.py"},
        {"name": "exclude_globs", "type": "string", "description": "Comma-separated path globs to exclude (default 'tests/*,test_*,*/tests/*').", "required": False, "default": ""},
        {"name": "max_files", "type": "integer", "description": "Max .py files parsed (1-60, default 30).", "required": False, "default": 30},
        {"name": "max_dirs", "type": "integer", "description": "Max directory summary rows (1-30, default 12).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "description": "Per module/docstring/reason/hint char cap (1-500, default 200).", "required": False, "default": 200},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the map ran (a repo with skipped files is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "root", "type": "string", "description": "Scanned root (working_dir or '<inline>').", "required": False},
        {"name": "file_count", "type": "integer", "description": "Files actually parsed.", "required": False},
        {"name": "dir_count", "type": "integer", "description": "Top-level dirs summarized.", "required": False},
        {"name": "module_count", "type": "integer", "description": "Modules in the capped map.", "required": False},
        {"name": "entry_point_count", "type": "integer", "description": "Detected entry points.", "required": False},
        {"name": "modules", "type": "list", "description": "Capped [{path,role,doc,defs,classes,imports,loc,layer,reason}] rows.", "required": False},
        {"name": "dirs", "type": "list", "description": "Capped [{dir,files,loc,dominant_role,import_edges,reason}] rows.", "required": False},
        {"name": "entry_points", "type": "list", "description": "Capped [{path,kind,symbol,reason}] rows.", "required": False},
        {"name": "layers", "type": "list", "description": "Capped first-party import depth hints {module,depth,depends_on}.", "required": False},
        {"name": "skipped", "type": "list", "description": "Capped [{path,reason}] rows (syntax error, over-size cap, path-guard denial, glob exclusion).", "required": False},
        {"name": "clean", "type": "boolean", "description": "True when no file was skipped and at least one module was parsed.", "required": True},
        {"name": "outline_hint", "type": "string", "description": "Ready-to-paste code_outline params for the top module.", "required": False},
        {"name": "read_hint", "type": "string", "description": "Ready-to-paste read_from_file params for the top module or entry point.", "required": False},
        {"name": "impact_hint", "type": "string", "description": "Ready-to-paste change_impact / call_site_audit params for the entry point's main symbol.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/dirs/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed sources_json, bad caps, path-guard denial of root or empty tree.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the mapper (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Capped JSON of the last map; pass back via state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "max_files", "type": "integer", "label": "Max Files", "description": "Maximum .py files parsed (1-60).", "required": False, "default": 30},
        {"name": "max_dirs", "type": "integer", "label": "Max Dirs", "description": "Maximum directory summary rows (1-30).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per text/reason/hint char cap (1-500).", "required": False, "default": 200},
    ],
}
