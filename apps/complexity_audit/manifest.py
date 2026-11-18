"""Manifest for the complexity_audit app (dev department)."""

MANIFEST = {
    "app_id": "complexity_audit",
    "name": "Complexity Audit",
    "description": (
        "Deterministic read-only AST complexity auditor for the coding loop: "
        "parse (never execute) path-guarded working-dir .py files or bounded "
        "inline sources, compute cyclomatic complexity, max nesting, statement "
        "and argument counts per function, and emit capped ranked hotspots, "
        "risk-band counts, a clean flag and ready-to-paste change_impact / "
        "code_outline / read_from_file params. Stdlib + path_guard, parse-only, "
        "tab-state, no execution, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🌀",
    "parameters": [
        {"name": "op", "type": "string", "description": "audit|clear (default audit). audit parses sources/paths and emits a report; clear resets state.", "required": False, "default": "audit", "enum": ["audit", "clear"]},
        {"name": "paths", "type": "list", "description": "List (or JSON string list) of path-guarded .py paths to scan, relative to working_dir. Ignored when sources is supplied.", "required": False},
        {"name": "sources", "type": "list", "description": "Optional list (or JSON string list) of {name, code} inline sources; offline path, no file reads.", "required": False},
        {"name": "working_dir", "type": "string", "description": "Root for relative paths (path-guard scoped). Defaults to agent working_dir.", "required": False, "default": ""},
        {"name": "thresholds", "type": "object", "description": "Optional {high, medium} complexity thresholds as an object or JSON string (1 <= medium <= high <= 100; defaults high=11, medium=6).", "required": False},
        {"name": "include_private", "type": "boolean", "description": "Include _leading-underscore functions/methods (default false).", "required": False, "default": False},
        {"name": "max_files", "type": "integer", "description": "Max files/sources parsed (1-40, default 20).", "required": False, "default": 20},
        {"name": "max_rows", "type": "integer", "description": "Max hotspot rows emitted (1-60, default 20).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per reason/qualname char cap (1-500, default 240).", "required": False, "default": 240},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when at least one function was parsed and a report was emitted (empty rows with no functions is valid).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "files_scanned", "type": "integer", "description": "Files/sources actually parsed.", "required": False},
        {"name": "functions", "type": "integer", "description": "Functions/methods measured.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{file,line,name,qualname,complexity,nesting,statements,args,risk,reason}] rows ranked by complexity desc, nesting desc, line asc.", "required": False},
        {"name": "counts", "type": "object", "description": "{high,medium,low} function counts by risk band.", "required": False},
        {"name": "clean", "type": "boolean", "description": "True when no function reaches the high threshold.", "required": True},
        {"name": "top_hint", "type": "string", "description": "Capped ready-to-paste change_impact params for the top hotspot (definition + current signature).", "required": False},
        {"name": "outline_hint", "type": "string", "description": "Capped ready-to-paste code_outline params for the top hotspot's file.", "required": False},
        {"name": "focus_hint", "type": "string", "description": "Capped ready-to-paste read_from_file params at the top hotspot's location.", "required": False},
        {"name": "thresholds_used", "type": "object", "description": "{high,medium} thresholds actually applied.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/functions/rows/chars were capped or a window was cropped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty/malformed inputs, bad op/caps/thresholds, path-guard denial or a parse failure.", "required": False},
    ],
    "config_schema": [
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Max hotspot rows emitted (1-60).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per reason/qualname char cap (1-500).", "required": False, "default": 240},
        {"name": "thresholds", "type": "string", "label": "Thresholds", "description": "JSON object {\"high\":11,\"medium\":6} of complexity thresholds.", "required": False, "default": "{\"high\":11,\"medium\":6}"},
        {"name": "include_private", "type": "boolean", "label": "Include Private", "description": "Include _leading-underscore functions/methods.", "required": False, "default": False},
    ],
}
