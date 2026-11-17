MANIFEST = {
    "app_id": "stage_digest",
    "name": "Stage Digest",
    "description": (
        "Read the agent's open tabs into one compact, tab-readable digest: "
        "per-tab app_id / label / status / result summary, a present-vs-expected "
        "check against a named recipe (missing stages flagged), and a capped "
        "handoff-ready JSON of key results. Read-only collect/observe counterpart "
        "to workflow's fan-out. Tabs, characters and wall-clock time are capped."
    ),
    "version": "1.0.0",
    "author": "system",
    "icon": "🧾",
    "parameters": [
        {
            "name": "agent_id",
            "type": "string",
            "description": "Agent whose open tabs are read (the runner injects the current agent).",
            "required": False,
            "default": "",
        },
        {
            "name": "recipe",
            "type": "string",
            "description": "Expected stage set used for the present/missing check.",
            "required": False,
            "default": "search_read_edit_test",
            "enum": ["search_read_edit_test", "research", "custom"],
        },
        {
            "name": "expected",
            "type": "string",
            "description": "Comma-separated app_ids expected (used when recipe=custom).",
            "required": False,
            "default": "",
        },
        {
            "name": "tabs",
            "type": "list",
            "description": (
                "Explicit [{app_id, tab_label?, result?, error?}] fallback when live "
                "tabs are unavailable; the pure/offline simulator path."
            ),
            "required": False,
        },
        {
            "name": "max_tabs",
            "type": "integer",
            "description": "Maximum tabs summarized (hard cap 30).",
            "required": False,
            "default": 15,
        },
        {
            "name": "max_chars",
            "type": "integer",
            "description": "Character cap for the digest and handoff JSON (hard cap 12000).",
            "required": False,
            "default": 6000,
        },
        {
            "name": "timeout_seconds",
            "type": "integer",
            "description": "Soft wall-clock budget for reading tabs (hard cap 30).",
            "required": False,
            "default": 5,
        },
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a tab set was read and summarized.", "required": True},
        {"name": "recipe", "type": "string", "description": "Recipe used for the present/missing check.", "required": False},
        {"name": "source", "type": "string", "description": "Tab source used: 'tabs' or 'agent_id'.", "required": False},
        {"name": "tab_count", "type": "integer", "description": "Number of tabs summarized.", "required": False},
        {"name": "tabs", "type": "list", "description": "Capped [{app_id, tab_label, status, summary}] rows.", "required": False},
        {"name": "present", "type": "list", "description": "Expected app_ids that are open.", "required": False},
        {"name": "missing", "type": "list", "description": "Expected app_ids not open.", "required": False},
        {"name": "digest", "type": "string", "description": "Compact, tab-readable digest text (capped).", "required": False},
        {"name": "handoff_json", "type": "string", "description": "Capped JSON of key tab results for handoff.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "Whether tabs, digest or handoff were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error when no tab source is available.", "required": False},
    ],
    "config_schema": [
        {
            "name": "recipe",
            "type": "string",
            "label": "Default Recipe",
            "description": "Recipe used when the caller does not pass one.",
            "required": False,
            "default": "search_read_edit_test",
        },
        {
            "name": "max_tabs",
            "type": "integer",
            "label": "Max Tabs",
            "description": "Default tab cap when the caller does not pass one.",
            "required": False,
            "default": 15,
        },
        {
            "name": "max_chars",
            "type": "integer",
            "label": "Max Chars",
            "description": "Default digest/JSON cap when the caller does not pass one.",
            "required": False,
            "default": 6000,
        },
    ],
}
