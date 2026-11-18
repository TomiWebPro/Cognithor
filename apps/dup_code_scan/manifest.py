"""Manifest for the dup_code_scan app (dev department)."""

MANIFEST = {
    "app_id": "dup_code_scan",
    "name": "Duplicate Code Scan",
    "description": (
        "Deterministic read-only clone detector for the coding loop: parse "
        "(never execute) path-guarded working-dir .py files or bounded inline "
        "sources, tokenize each function/method body, and emit capped clone "
        "pairs with similarity, line refs, per-risk counts, a clean flag and "
        "ready-to-paste read_from_file / change_impact params. Stdlib + "
        "path_guard, parse-only, tab-state."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧬",
    "parameters": [
        {"name": "op", "type": "string", "description": "scan|list|clear (default scan). scan parses sources and reports clone pairs.", "required": False, "default": "scan", "enum": ["scan", "list", "clear"]},
        {"name": "paths_json", "type": "string", "description": "JSON list of .py paths relative to working_dir (default: scan working_dir tree up to max_files).", "required": False, "default": "[]"},
        {"name": "sources_json", "type": "string", "description": "Optional JSON list of {name,code} inline sources to scan alongside files.", "required": False, "default": "[]"},
        {"name": "working_dir", "type": "string", "description": "Base directory for relative paths (path-guard anchored here; default agent cwd).", "required": False, "default": ""},
        {"name": "min_tokens", "type": "integer", "description": "Minimum normalized token-stream length for a function to be compared (4-100, default 12).", "required": False, "default": 12},
        {"name": "threshold", "type": "string", "description": "Similarity needed to report a clone pair (0-1, default 0.8). String: validated in handler.", "required": False, "default": "0.8"},
        {"name": "exact_threshold", "type": "string", "description": "Similarity at or above which a pair is labelled exact rather than near (0-1, default 0.98).", "required": False, "default": "0.98"},
        {"name": "max_files", "type": "integer", "description": "Max files parsed (1-200, default 60).", "required": False, "default": 60},
        {"name": "max_units", "type": "integer", "description": "Max functions/methods compared (1-400, default 200).", "required": False, "default": 200},
        {"name": "max_pairs", "type": "integer", "description": "Max clone pairs emitted (1-60, default 20).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per name/reason/snippet char cap (1-500, default 200).", "required": False, "default": 200},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when parse + comparison completed (clean/no pairs is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "files_scanned", "type": "integer", "description": "Files parsed (capped).", "required": False},
        {"name": "units", "type": "integer", "description": "Functions/methods compared (capped).", "required": False},
        {"name": "pairs", "type": "list", "description": "Capped [{a:{file,line,name}, b:{file,line,name}, similarity, shared_tokens, kind, reason}] rows sorted by similarity desc.", "required": False},
        {"name": "dup_count", "type": "integer", "description": "Number of clone pairs found (capped).", "required": False},
        {"name": "exact_count", "type": "integer", "description": "Pairs at or above exact_threshold.", "required": False},
        {"name": "clean", "type": "boolean", "description": "True when no pair met the threshold.", "required": True},
        {"name": "read_hint", "type": "string", "description": "Ready-to-paste read_from_file params for both pair members (top pair).", "required": False},
        {"name": "impact_hint", "type": "string", "description": "Ready-to-paste change_impact params for one member of the top pair (consolidation target).", "required": False},
        {"name": "skipped", "type": "list", "description": "Capped [{path,reason}] rows for syntax errors, binary files, short functions.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/units/pairs/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, path-guard denial, bad op/threshold/caps.", "required": False},
    ],
    "config_schema": [
        {"name": "min_tokens", "type": "integer", "label": "Min Tokens", "description": "Min token-stream length to compare (4-100).", "required": False, "default": 12},
        {"name": "threshold", "type": "string", "label": "Similarity Threshold", "description": "Similarity to report a clone pair (0-1).", "required": False, "default": "0.8"},
        {"name": "max_pairs", "type": "integer", "label": "Max Pairs", "description": "Max clone pairs emitted (1-60).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per name/reason char cap (1-500).", "required": False, "default": 200},
    ],
}
