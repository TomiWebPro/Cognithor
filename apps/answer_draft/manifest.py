MANIFEST = {
    "app_id": "answer_draft",
    "name": "Answer Draft",
    "description": (
        "Per-agent tab-state cited-answer composer: register numbered sources, "
        "add claims bound to source ids, render a compact answer with inline "
        "[n] citations and an unsupported-claim flag. No network or filesystem I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📝",
    "parameters": [
        {"name": "op", "type": "string", "description": "init|add_source|add_claim|render|clear (default render).", "required": False, "default": "render", "enum": ["init", "add_source", "add_claim", "render", "clear"]},
        {"name": "title", "type": "string", "description": "Answer title/question for op=init.", "required": False},
        {"name": "source_id", "type": "string", "description": "Short source id (e.g. S1) for op=add_source.", "required": False},
        {"name": "url", "type": "string", "description": "Source URL for op=add_source.", "required": False},
        {"name": "source_title", "type": "string", "description": "Human source title for op=add_source.", "required": False},
        {"name": "claim", "type": "string", "description": "Claim sentence for op=add_claim.", "required": False},
        {"name": "source_ids", "type": "string", "description": "Comma-separated source ids a claim cites (op=add_claim).", "required": False, "default": ""},
        {"name": "sources", "type": "list", "description": "Seed [{id,url,title}] list when opening/init.", "required": False},
        {"name": "claims", "type": "list", "description": "Seed [{text,source_ids}] list when opening/init.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent whose open tabs are read for the optional live path.", "required": False},
        {"name": "tab_label", "type": "string", "description": "Open tab label to read evidence fields from (live path).", "required": False},
        {"name": "max_claims", "type": "integer", "description": "Claim cap (max 30).", "required": False, "default": 12},
        {"name": "max_sources", "type": "integer", "description": "Source cap (max 30).", "required": False, "default": 12},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "title", "type": "string", "description": "Current answer title.", "required": False},
        {"name": "draft", "type": "string", "description": "Capped rendered answer with inline [n] citations and a numbered source list (op=render).", "required": False},
        {"name": "claim_count", "type": "integer", "description": "Number of claims.", "required": True},
        {"name": "source_count", "type": "integer", "description": "Number of sources.", "required": True},
        {"name": "unsupported", "type": "list", "description": "1-based indexes of claims with no resolvable source id.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when the rendered draft was capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on invalid op, empty text, missing id or duplicate source.", "required": False},
    ],
    "config_schema": [
        {"name": "max_claims", "type": "integer", "label": "Max Claims", "description": "Maximum claim rows kept (1-30).", "required": False, "default": 12},
        {"name": "max_sources", "type": "integer", "label": "Max Sources", "description": "Maximum source rows kept (1-30).", "required": False, "default": 12},
        {"name": "max_draft_chars", "type": "integer", "label": "Max Draft Chars", "description": "Rendered answer char cap (max 4000).", "required": False, "default": 2000},
    ],
}
