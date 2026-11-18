MANIFEST = {
    "app_id": "param_bridge",
    "name": "Param Bridge",
    "description": (
        "Read-only output-to-params adapter for composed runs: resolve dotted "
        "paths from a source JSON object, coerce types, apply defaults for "
        "missing fields, emit target params + a ready-to-paste params_json, "
        "coerced/missing lists, issues and a valid flag. Offline, stdlib, no I/O."
    ),
    "version": "1.0.0",
    "author": "media",
    "icon": "🔗",
    "parameters": [
        {"name": "op", "type": "string", "description": "map|clear (default map).", "required": False, "default": "map", "enum": ["map", "clear"]},
        {"name": "source_json", "type": "string", "description": "JSON object to read fields from (app result or handoff card).", "required": False},
        {"name": "mapping_json", "type": "string", "description": "JSON list of rules {target, source_path, type?, default?, required?}. Primary input.", "required": False},
        {"name": "bridge_state", "type": "string", "description": "Optional tab-authoritative seed {source, mapping} used when source_json/mapping_json are absent.", "required": False},
        {"name": "strict", "type": "boolean", "description": "If true, a missing/uncoercible required field is a clean success=False error (default false -> valid=false).", "required": False, "default": False},
        {"name": "max_fields", "type": "integer", "description": "Max mapping rules consumed (1-60).", "required": False, "default": 30},
        {"name": "max_depth", "type": "integer", "description": "Max dotted-path segments (1-8).", "required": False, "default": 5},
        {"name": "max_chars", "type": "integer", "description": "Per value/issue char cap (max 1000).", "required": False, "default": 300},
        {"name": "timeout_seconds", "type": "integer", "description": "Soft wall-clock budget for mapping (hard cap 30).", "required": False, "default": 5},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a mapping pass completed (invalid mapping in non-strict mode is still a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "mapped_count", "type": "integer", "description": "Targets successfully populated.", "required": False},
        {"name": "params", "type": "dict", "description": "Assembled target params object.", "required": False},
        {"name": "params_json", "type": "string", "description": "Ready-to-paste JSON string of params for the target app's params field.", "required": False},
        {"name": "coerced", "type": "list", "description": "Targets whose value was type-coerced.", "required": False},
        {"name": "missing", "type": "list", "description": "Targets with a missing source path (default used when supplied).", "required": False},
        {"name": "issues", "type": "list", "description": "Capped [{target, reason}] rows for failed/uncoercible mappings.", "required": False},
        {"name": "valid", "type": "boolean", "description": "False when any required target is missing/uncoercible.", "required": False},
        {"name": "bridge_state", "type": "string", "description": "Compact JSON {source, mapping} seed for the last mapping (tab-authoritative).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when rules/depth/values were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on malformed JSON, bad rule, or a missing/uncoercible required field in strict mode.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the bridge (runner-injected).", "required": False},
    ],
    "config_schema": [
        {"name": "max_fields", "type": "integer", "label": "Max Fields", "description": "Maximum mapping rules consumed (1-60).", "required": False, "default": 30},
        {"name": "max_depth", "type": "integer", "label": "Max Depth", "description": "Maximum dotted-path segments (1-8).", "required": False, "default": 5},
        {"name": "max_chars", "type": "string", "label": "Max Chars", "description": "Per value/issue char cap (1-1000).", "required": False, "default": "300"},
    ],
}
