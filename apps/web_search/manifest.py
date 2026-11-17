MANIFEST = {
    "app_id": "web_search",
    "name": "Web Search",
    "description": "Search the web for a query and return top result links, titles, and snippets. Uses DuckDuckGo Lite search (no API key required).",
    "version": "1.0.0",
    "author": "system",
    "icon": "🔎",
    "parameters": [
        {
            "name": "query",
            "type": "string",
            "description": "Search query text",
            "required": True,
        },
        {
            "name": "max_results",
            "type": "integer",
            "description": "Maximum number of results to return (max 10)",
            "required": False,
            "default": 5,
        },
        {
            "name": "timeout_seconds",
            "type": "integer",
            "description": "Request timeout in seconds (max 30)",
            "required": False,
            "default": 10,
        },
    ],
    "outputs": [
        {"name": "query", "type": "string", "description": "Search query", "required": True},
        {"name": "results", "type": "list", "description": "Search results with title, url, snippet", "required": True},
        {"name": "result_count", "type": "integer", "description": "Number of results returned", "required": True},
        {"name": "truncated", "type": "boolean", "description": "Whether results were truncated", "required": False},
        {"name": "error", "type": "string", "description": "Error message when failed", "required": False},
    ],
}
