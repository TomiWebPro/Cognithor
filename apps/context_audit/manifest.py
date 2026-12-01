MANIFEST = {
    "app_id": "context_audit",
    "name": "Context Audit",
    "description": (
        "Read-only tab-hygiene auditor: from an explicit capped tabs_json (or an "
        "optional allowlisted live-tab read with offline fallback), classify each "
        "tab by staleness/size/duplicate/empty flags, estimate reclaimable chars, "
        "and emit a capped close_list plus a ready-to-paste close_tab hint. No tab "
        "mutation outside this app, no I/O, no execution."
    ),
    "version": "1.0.0",
    "author": "media",
    "icon": "🧹",
    "parameters": [
        {"name": "op", "type": "string", "description": "audit|clear (default audit).", "required": False, "default": "audit", "enum": ["audit", "clear"]},
        {"name": "tabs_json", "type": "string", "description": "JSON array of tab descriptors {id,label,app_id?,chars?,updated_turn?,executed?,staged?}. Primary offline path.", "required": False},
        {"name": "current_turn", "type": "integer", "description": "Agent turn number for staleness math (0 = derive from max updated_turn).", "required": False, "default": 0},
        {"name": "stale_turns", "type": "integer", "description": "Turns without update before a tab is stale (1-100).", "required": False, "default": 3},
        {"name": "oversized_chars", "type": "integer", "description": "Char count above which a tab is oversized (100-20000).", "required": False, "default": 8000},
        {"name": "include_fresh", "type": "boolean", "description": "Include fresh tabs in close_list when oversized/duplicate (default false).", "required": False, "default": False},
        {"name": "max_tabs", "type": "integer", "description": "Max tab descriptors consumed (1-100).", "required": False, "default": 60},
        {"name": "max_close", "type": "integer", "description": "Max close_list ids emitted (1-50).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per reason/label char cap (1-1000).", "required": False, "default": 300},
        {"name": "audit_state", "type": "string", "description": "Capped JSON seed/transplant of the last audit summary; wins over tab state when supplied.", "required": False},
        {"name": "timeout_seconds", "type": "integer", "description": "Soft wall-clock budget for auditing (hard cap 30).", "required": False, "default": 5},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when an audit completed (a dirty audit is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "tab_count", "type": "integer", "description": "Number of tab descriptors audited.", "required": False},
        {"name": "total_chars", "type": "integer", "description": "Sum of reported tab char counts.", "required": False},
        {"name": "reclaimable_chars", "type": "integer", "description": "Estimated chars reclaimed by closing close_list tabs.", "required": False},
        {"name": "stale_count", "type": "integer", "description": "Tabs classified stale.", "required": False},
        {"name": "duplicate_count", "type": "integer", "description": "Tabs flagged as duplicates of an earlier tab.", "required": False},
        {"name": "oversized_count", "type": "integer", "description": "Tabs flagged oversized.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{id,label,app,chars,staleness,flags,reason}] rows.", "required": False},
        {"name": "close_list", "type": "list", "description": "Capped tab ids to close, ordered by reclaimable chars desc.", "required": False},
        {"name": "close_hint", "type": "string", "description": "Ready-to-paste close_tab command sequence for close_list ids.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when tabs/rows/close/reason text were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty/malformed tabs_json, bad thresholds or missing tab id.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the audit (runner-injected).", "required": False},
        {"name": "audit_state", "type": "string", "description": "Full capped JSON audit summary; pass it back as audit_state for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "stale_turns", "type": "integer", "label": "Stale Turns", "description": "Turns without update before a tab is stale (1-100).", "required": False, "default": 3},
        {"name": "oversized_chars", "type": "integer", "label": "Oversized Chars", "description": "Char count above which a tab is oversized (100-20000).", "required": False, "default": 8000},
        {"name": "max_close", "type": "integer", "label": "Max Close", "description": "Maximum close_list ids emitted (1-50).", "required": False, "default": 20},
        {"name": "include_fresh", "type": "boolean", "label": "Include Fresh", "description": "Include freshly-updated tabs in the audit.", "required": False, "default": False},
        {"name": "max_tabs", "type": "integer", "label": "Max Tabs", "description": "Maximum tab descriptors scanned (1-100).", "required": False, "default": 60},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per-reason char cap (1-1000).", "required": False, "default": 300},
    ],
}
