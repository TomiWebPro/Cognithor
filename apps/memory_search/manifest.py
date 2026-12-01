MANIFEST = {
    "app_id": "memory_search",
    "name": "Memory Search",
    "description": (
        "Full-text search across this agent's three built-in memory tiers "
        "(temporal notes, append-only diary, and past actions). Terms are "
        "matched case-insensitively (all terms must appear); results are "
        "snippet-truncated and capped. This fills the gap that notes expire "
        "by interaction counter and the diary tab has no search of its own."
    ),
    "version": "1.0.0",
    "author": "dept/mem",
    "icon": "🔍",
    "parameters": [
        {
            "name": "query",
            "type": "string",
            "description": "Search text; whitespace-separated terms are ANDed",
            "required": True,
        },
        {
            "name": "tiers",
            "type": "string",
            "description": "Comma-separated tiers to search: notes, diary, past_actions (or 'all')",
            "required": False,
            "default": "all",
        },
        {
            "name": "max_results",
            "type": "integer",
            "description": "Maximum matches to return (1-100)",
            "required": False,
            "default": 20,
        },
        {
            "name": "snippet_chars",
            "type": "integer",
            "description": "Maximum characters per result snippet (max 600)",
            "required": False,
            "default": 200,
        },
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the search completed", "required": True},
        {"name": "query", "type": "string", "description": "The search query", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent whose memory was searched", "required": False},
        {"name": "tiers", "type": "string", "description": "Tiers that were searched", "required": False},
        {"name": "matches", "type": "list", "description": "Matching snippets (tier, label, snippet)", "required": False},
        {"name": "match_count", "type": "integer", "description": "Total matches found", "required": False},
        {"name": "returned_count", "type": "integer", "description": "Matches actually returned", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True if results or snippets were capped", "required": False},
        {"name": "error", "type": "string", "description": "Error message when unsuccessful", "required": False},
    ],
    "config_schema": [
        {
            "name": "max_results",
            "type": "integer",
            "label": "Default Max Results",
            "description": "Default cap on returned matches (1-100).",
            "required": False,
            "default": 20,
        },
        {
            "name": "snippet_chars",
            "type": "integer",
            "label": "Default Snippet Chars",
            "description": "Default snippet length in characters (max 600).",
            "required": False,
            "default": 200,
        },
        {
            "name": "per_tier_cap",
            "type": "integer",
            "label": "Per-Tier Scan Cap",
            "description": "Max entries scanned per memory tier (1-500). A tier hitting the cap reports truncated.",
            "required": False,
            "default": 100,
        },
        {
            "name": "tiers",
            "type": "string",
            "label": "Default Tiers",
            "description": "Comma-separated tiers to search by default (notes, diary, past_actions or all).",
            "required": False,
            "default": "all",
        },
    ],
    "timeout_seconds": 10,
}
