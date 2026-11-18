MANIFEST = {
    "app_id": "contract_diff",
    "name": "Contract Diff",
    "description": (
        "Read-only app I/O contract differ for composed runs: compare a baseline "
        "shape to an observed shape, infer types, report added/removed/retyped/"
        "renamed keys with a breaking flag and compatible score, and emit "
        "ready-to-paste param_bridge/plan_dryrun fixes. Offline, stdlib, no I/O."
    ),
    "version": "1.0.0",
    "author": "media",
    "icon": "🧾",
    "parameters": [
        {"name": "op", "type": "string", "description": "diff|clear (default diff).", "required": False, "default": "diff", "enum": ["diff", "clear"]},
        {"name": "baseline_json", "type": "string", "description": "JSON object of the prior shape {key: sample_value} (e.g. a contract_ledger record's produces). Primary input.", "required": False},
        {"name": "observed_json", "type": "string", "description": "JSON object of the current shape {key: sample_value}. Primary input.", "required": False},
        {"name": "side", "type": "string", "description": "produces|accepts|both — which side drives breaking severity (default both).", "required": False, "default": "both", "enum": ["produces", "accepts", "both"]},
        {"name": "infer_types", "type": "boolean", "description": "Infer key types from sample values for retype detection (default true).", "required": False, "default": True},
        {"name": "strict_types", "type": "boolean", "description": "Treat int-vs-float and list-vs-object as retypes (default false).", "required": False, "default": False},
        {"name": "rename_similarity", "type": "string", "description": "Name similarity 0-1 above which a removed+added pair is suggested as a rename (default 0.8). String: validated in handler.", "required": False, "default": "0.8"},
        {"name": "app_id", "type": "string", "description": "Optional app whose shape changed (used for focus_hint).", "required": False, "default": ""},
        {"name": "max_keys", "type": "integer", "description": "Max keys per side consumed (1-200).", "required": False, "default": 80},
        {"name": "max_rows", "type": "integer", "description": "Max rows per list output (1-100).", "required": False, "default": 24},
        {"name": "max_chars", "type": "integer", "description": "Per sketch/reason char cap (1-1000).", "required": False, "default": 240},
        {"name": "timeout_seconds", "type": "integer", "description": "Soft wall-clock budget for pairing (hard cap 30).", "required": False, "default": 5},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when both shapes parsed and diffed (findings are a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "baseline_keys", "type": "integer", "description": "Keys in the baseline shape.", "required": False},
        {"name": "observed_keys", "type": "integer", "description": "Keys in the observed shape.", "required": False},
        {"name": "breaking_count", "type": "integer", "description": "Findings that break downstream tokens.", "required": False},
        {"name": "breaking", "type": "boolean", "description": "True when at least one breaking finding exists.", "required": False},
        {"name": "compatible_score", "type": "integer", "description": "Rounded 0-100 share of baseline keys still present with compatible type.", "required": False},
        {"name": "added", "type": "list", "description": "Capped [{key, sample, type}] rows present only in observed.", "required": False},
        {"name": "removed", "type": "list", "description": "Capped [{key, sample, type, reason}] rows present only in baseline (breaking on produces/both).", "required": False},
        {"name": "retyped", "type": "list", "description": "Capped [{key, before_type, after_type, reason}] rows.", "required": False},
        {"name": "renamed", "type": "list", "description": "Capped [{from_key, to_key, similarity}] suggestions for likely renames.", "required": False},
        {"name": "bridge_params", "type": "dict", "description": "Ready-to-paste param_bridge params {source_json, mapping_json} remapping old keys to new/renamed keys.", "required": False},
        {"name": "dryrun_params", "type": "dict", "description": "Ready-to-paste plan_dryrun params {samples_json, produces_json} keyed by the baseline token names with new samples/types.", "required": False},
        {"name": "focus_hint", "type": "string", "description": "Ready-to-paste code_grep hint for the app whose shape changed (empty when clean).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when keys/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty/malformed shapes, non-object JSON or bad rename_similarity.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the diff (runner-injected).", "required": False},
    ],
    "config_schema": [
        {"name": "side", "type": "string", "label": "Side", "description": "produces|accepts|both drives breaking severity (default both).", "required": False, "default": "both"},
        {"name": "strict_types", "type": "boolean", "label": "Strict Types", "description": "Treat int-vs-float and list-vs-object as retypes.", "required": False, "default": False},
        {"name": "rename_similarity", "type": "string", "label": "Rename Similarity", "description": "Name similarity 0-1 for rename suggestions (default 0.8).", "required": False, "default": "0.8"},
        {"name": "max_keys", "type": "integer", "label": "Max Keys", "description": "Maximum keys per side (1-200).", "required": False, "default": 80},
    ],
}
