MANIFEST = {
    "app_id": "value_provenance",
    "name": "Value Provenance",
    "description": (
        "Deterministic offline value-lineage and taint tracker for composed runs: "
        "record where each handed-off field came from, follow source_step links "
        "from a target field to its origins, flag unbound / stale / untrusted / "
        "unverified values, and emit a compact lineage map plus ready-to-paste "
        "plan_dryrun / step_check / param_bridge / answer_review / run_report / "
        "assumption_ledger handoffs. Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧬",
    "parameters": [
        {"name": "op", "type": "string", "description": "record|trace|list|clear (default trace).", "required": False, "default": "trace", "enum": ["record", "trace", "list", "clear"]},
        {"name": "name", "type": "string", "description": "Named lineage graph (default 'default').", "required": False, "default": "default"},
        {"name": "edges_json", "type": "string", "description": "JSON list of {field,step?,app_id?,value?,source_step?,source_field?,source_app?,status?,as_of?} edges; JSON string accepted.", "required": False, "default": "[]"},
        {"name": "target_fields", "type": "string", "description": "Comma-separated field names to trace (empty = all leaf fields).", "required": False, "default": ""},
        {"name": "as_of", "type": "string", "description": "Reference ISO date/time for staleness; edges with an older as_of are stale.", "required": False, "default": ""},
        {"name": "stale_after_seconds", "type": "integer", "description": "Age threshold for a dated origin to be stale (0 = off; 1-8640000, default 0).", "required": False, "default": 0},
        {"name": "untrusted_statuses", "type": "string", "description": "Comma-separated origin statuses treated as untrusted (default refuted,uncertain,failed,fallback,skipped).", "required": False, "default": "refuted,uncertain,failed,fallback,skipped"},
        {"name": "require_check", "type": "boolean", "description": "When true, an origin with no step_check pass record is flagged unverified.", "required": False, "default": True},
        {"name": "max_edges", "type": "integer", "description": "Max edges retained (1-200, default 80).", "required": False, "default": 80},
        {"name": "max_depth", "type": "integer", "description": "Max lineage hops traced (1-12, default 6).", "required": False, "default": 6},
        {"name": "max_chars", "type": "integer", "description": "Per value/reason/hint char cap (1-500, default 200).", "required": False, "default": 200},
        {"name": "agent_id", "type": "string", "description": "State owner (trusted harness id injected by the runner).", "required": False, "default": ""},
        {"name": "state_json", "type": "string", "description": "Capped JSON seed/transplant of the lineage registry; wins over tab state when supplied.", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op ran (tainted values are a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Lineage graph used/affected.", "required": False},
        {"name": "edge_count", "type": "integer", "description": "Edges in the graph after the op.", "required": False},
        {"name": "traced_count", "type": "integer", "description": "Target fields traced.", "required": False},
        {"name": "origin_count", "type": "integer", "description": "Distinct origins reached across all traces.", "required": False},
        {"name": "flag_counts", "type": "object", "description": "Counts by fixed flag {unbound,stale,untrusted,unverified,cycle} (zeros included).", "required": False},
        {"name": "trustworthy", "type": "boolean", "description": "True when no traced field carries any flag and no cycle was found.", "required": False},
        {"name": "fields", "type": "list", "description": "Capped [{field,chain,origin,flags,status,as_of,reason}] rows, flagged fields first.", "required": False},
        {"name": "tainted", "type": "list", "description": "Capped [{field,flags,reason}] rows for flagged target fields.", "required": False},
        {"name": "cycles", "type": "list", "description": "Capped field chains that loop back on themselves.", "required": False},
        {"name": "report", "type": "string", "description": "Compact tab-readable lineage map with per-field flags.", "required": False},
        {"name": "dryrun_hint", "type": "string", "description": "Ready-to-paste plan_dryrun params to re-rehearse a tainted chain.", "required": False},
        {"name": "check_hint", "type": "string", "description": "Ready-to-paste step_check params for unverified origins.", "required": False},
        {"name": "remap_hint", "type": "string", "description": "Ready-to-paste param_bridge params to re-map from a trusted origin.", "required": False},
        {"name": "ground_hint", "type": "string", "description": "Ready-to-paste answer_review / grounding_check params for tainted answer fields.", "required": False},
        {"name": "report_hint", "type": "string", "description": "Ready-to-paste run_report params recording trust as a quality signal.", "required": False},
        {"name": "assumption_hint", "type": "string", "description": "Ready-to-paste assumption_ledger.declare params for unverifiable origins.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when edges/chains/fields/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, bad caps/flags/as_of, or unknown op.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent owning the graph (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Full capped lineage registry; pass back via state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "stale_after_seconds", "type": "integer", "label": "Stale After Seconds", "description": "Age threshold for a dated origin to be stale (0 = off).", "required": False, "default": 0},
        {"name": "untrusted_statuses", "type": "string", "label": "Untrusted Statuses", "description": "Comma-separated origin statuses treated as untrusted.", "required": False, "default": "refuted,uncertain,failed,fallback,skipped"},
        {"name": "max_edges", "type": "integer", "label": "Max Edges", "description": "Maximum edges retained (1-200).", "required": False, "default": 80},
        {"name": "max_depth", "type": "integer", "label": "Max Depth", "description": "Maximum lineage hops traced (1-12).", "required": False, "default": 6},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per value/reason/hint char cap (1-500).", "required": False, "default": 200},
    ],
}
