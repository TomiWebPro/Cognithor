MANIFEST = {
    "app_id": "source_notebook",
    "name": "Source Notebook",
    "description": (
        "Per-agent research evidence ledger held entirely in tab state. "
        "Add/dedupe/visit sources with claims and quotes, list them, and build "
        "a citation-ready synthesis draft. No network or filesystem I/O — "
        "state survives the per-turn context rebuild via tab params."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📚",
    "parameters": [
        {"name": "op", "type": "string", "description": "add|visit|remove|list|draft|clear (default list).", "required": False, "default": "list", "enum": ["add", "visit", "remove", "list", "draft", "clear"]},
        {"name": "url", "type": "string", "description": "Source URL (dedupe key) for op=add/visit.", "required": False},
        {"name": "title", "type": "string", "description": "Short source title for op=add.", "required": False},
        {"name": "claim", "type": "string", "description": "What this source supports, for op=add.", "required": False},
        {"name": "quote", "type": "string", "description": "Short supporting quote for op=add.", "required": False},
        {"name": "tags", "type": "string", "description": "Comma-separated tags for op=add.", "required": False},
        {"name": "index", "type": "integer", "description": "1-based source row for op=visit/remove.", "required": False},
        {"name": "draft_title", "type": "string", "description": "Heading for op=draft.", "required": False, "default": "Findings"},
        {"name": "max_sources", "type": "integer", "description": "Source cap (max 50).", "required": False, "default": 25},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "sources", "type": "list", "description": "Current capped [{url, title, claim, quote, tags, visited}] rows.", "required": True},
        {"name": "total", "type": "integer", "description": "Number of sources.", "required": True},
        {"name": "visited_count", "type": "integer", "description": "Sources marked visited.", "required": False},
        {"name": "duplicate", "type": "boolean", "description": "True when op=add matched an existing URL.", "required": False},
        {"name": "next_unvisited", "type": "string", "description": "URL of the first unvisited source (next to fetch).", "required": False},
        {"name": "draft", "type": "string", "description": "Citation-ready synthesis draft for op=draft.", "required": False},
        {"name": "error", "type": "string", "description": "Error on invalid op/index/url.", "required": False},
    ],
    "config_schema": [
        {"name": "max_sources", "type": "integer", "label": "Max Sources", "description": "Maximum rows kept in the ledger (1-50).", "required": False, "default": 25},
    ],
}
