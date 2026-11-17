MANIFEST = {
    "app_id": "feed_reader",
    "name": "Feed Reader",
    "description": (
        "Poll an RSS/Atom feed and render a compact list of recent items in a tab. "
        "Reuses the fetch_url destination-safety policy: blocks localhost/loopback, "
        "private, link-local, multicast, reserved and unspecified targets (including "
        "DNS results and redirects) by default; optional _app_config.allowed_hosts "
        "can explicitly allow specific hosts. Fetches are timeout/size capped."
    ),
    "version": "1.0.0",
    "author": "system",
    "icon": "📰",
    "parameters": [
        {
            "name": "url",
            "type": "string",
            "description": "HTTP or HTTPS URL of an RSS or Atom feed",
            "required": True,
        },
        {
            "name": "max_items",
            "type": "integer",
            "description": "Maximum number of feed items to return (max 20)",
            "required": False,
            "default": 10,
        },
        {
            "name": "timeout_seconds",
            "type": "integer",
            "description": "Request timeout in seconds (max 30)",
            "required": False,
            "default": 10,
        },
        {
            "name": "max_bytes",
            "type": "integer",
            "description": "Maximum response bytes to read (max 262144)",
            "required": False,
            "default": 65536,
        },
        {
            "name": "headers",
            "type": "object",
            "description": "Optional request headers as key/value pairs",
            "required": False,
            "default": {},
        },
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True if the feed was fetched and parsed", "required": True},
        {"name": "feed_title", "type": "string", "description": "Feed/channel title", "required": False},
        {"name": "items", "type": "list", "description": "Recent items: title, link, published, summary", "required": False},
        {"name": "item_count", "type": "integer", "description": "Number of items returned", "required": False},
        {"name": "final_url", "type": "string", "description": "Final URL after redirects", "required": False},
        {"name": "truncated", "type": "boolean", "description": "Whether items or any field was truncated", "required": False},
        {"name": "error", "type": "string", "description": "Error or policy message when blocked/failed", "required": False},
    ],
    "config_schema": [
        {
            "name": "allowed_hosts",
            "type": "string",
            "label": "Allowed Hosts",
            "description": "Optional comma-separated hostnames/domains allowed even if they resolve to non-public addresses (use with care).",
            "required": False,
            "default": "",
        },
    ],
}
