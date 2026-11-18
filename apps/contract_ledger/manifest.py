MANIFEST = {
    "app_id": "contract_ledger",
    "name": "Contract Ledger",
    "description": (
        "Per-agent tab-state registry of observed app I/O contracts for composing "
        "apps: record {app_id, params, result_json} observations, derive accepts/"
        "produces key lists, resolve {{label.field}} tokens and emit ready-to-paste "
        "plan_dryrun samples/produces and param_bridge mapping_json. Offline, no I/O."
    ),
    "version": "1.0.0",
    "author": "media",
    "icon": "📒",
    "parameters": [
        {"name": "op", "type": "string", "description": "observe|list|get|suggest|forget|clear (default list).", "required": False, "default": "list", "enum": ["observe", "list", "get", "suggest", "forget", "clear"]},
        {"name": "app_id", "type": "string", "description": "App id for op=observe/get/forget.", "required": False},
        {"name": "label", "type": "string", "description": "Optional tab_label the observation came from (default app_id).", "required": False, "default": ""},
        {"name": "params", "type": "string", "description": "JSON object of params passed to the app (op=observe); keys become accepts.", "required": False, "default": "{}"},
        {"name": "result_json", "type": "string", "description": "JSON object of the app result (op=observe); top-level keys become produces.", "required": False, "default": "{}"},
        {"name": "deep", "type": "boolean", "description": "Also index one level of nested dict keys as label.key (default false).", "required": False, "default": False},
        {"name": "tokens", "type": "string", "description": "Comma-separated {{label.field}} tokens for op=suggest.", "required": False, "default": ""},
        {"name": "observations_state", "type": "string", "description": "Capped JSON registry seed/transplant; wins over tab state when supplied.", "required": False},
        {"name": "max_records", "type": "integer", "description": "Max app records held (1-80).", "required": False, "default": 30},
        {"name": "max_keys", "type": "integer", "description": "Max accepts/produces keys per record (1-60).", "required": False, "default": 24},
        {"name": "max_rows", "type": "integer", "description": "Max rows per list/suggest output (1-80).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per sample/sketch char cap (max 2000).", "required": False, "default": 400},
        {"name": "timeout_seconds", "type": "integer", "description": "Soft wall-clock budget for indexing (hard cap 30).", "required": False, "default": 5},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied to the registry.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "record_count", "type": "integer", "description": "App records held after the op.", "required": False},
        {"name": "app_count", "type": "integer", "description": "Distinct app ids observed.", "required": False},
        {"name": "records", "type": "list", "description": "Capped [{app_id, labels, accepts, produces}] rows for list/get.", "required": False},
        {"name": "suggestions", "type": "list", "description": "Capped [{token, app_id, label, key, sample}] rows for suggest.", "required": False},
        {"name": "unresolved", "type": "list", "description": "Capped token strings with no observed producer.", "required": False},
        {"name": "dryrun_params", "type": "dict", "description": "Ready-to-paste plan_dryrun params {samples_json, produces_json} from resolved tokens.", "required": False},
        {"name": "bridge_params", "type": "dict", "description": "Ready-to-paste param_bridge params {source_json, mapping_json} for the first resolved token.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when records/keys/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, missing app_id or unknown op.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the op (runner-injected).", "required": False},
        {"name": "observations_state", "type": "string", "description": "Full capped JSON registry; pass it back as observations_state for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "max_records", "type": "integer", "label": "Max Records", "description": "Maximum app records held (1-80).", "required": False, "default": 30},
        {"name": "max_keys", "type": "integer", "label": "Max Keys", "description": "Maximum accepts/produces keys per record (1-60).", "required": False, "default": 24},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum rows per list/suggest output (1-80).", "required": False, "default": 20},
    ],
}
