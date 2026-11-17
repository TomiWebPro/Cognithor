MANIFEST = {
    "app_id": "http_api",
    "name": "HTTP API",
    "description": (
        "Generic templated REST caller for third-party APIs. A per-agent "
        "base_url + default headers come from _app_config (config_schema); "
        "each call adds a path, query params, headers and an optional body. "
        "Destination-safety policy like fetch_url: blocks localhost/loopback, "
        "private, link-local, multicast, reserved and unspecified targets "
        "(including DNS results and redirects) unless explicitly allowed via "
        "_app_config.allowed_hosts. Timeouts and response size are capped."
    ),
    "version": "1.0.0",
    "author": "system",
    "icon": "🔁",
    "parameters": [
        {
            "name": "base_url",
            "type": "string",
            "description": "Optional per-call base URL override (defaults to the configured base_url)",
            "required": False,
            "default": "",
        },
        {
            "name": "method",
            "type": "string",
            "description": "HTTP method to send",
            "required": False,
            "default": "GET",
            "enum": ["GET", "POST", "PUT", "PATCH", "DELETE"],
        },
        {
            "name": "path",
            "type": "string",
            "description": "Path appended to the base URL (e.g. 'users/42')",
            "required": False,
            "default": "",
        },
        {
            "name": "query",
            "type": "object",
            "description": "Query parameters as key/value pairs",
            "required": False,
            "default": {},
        },
        {
            "name": "headers",
            "type": "object",
            "description": "Per-call headers as key/value pairs (merged over configured headers)",
            "required": False,
            "default": {},
        },
        {
            "name": "body",
            "type": "string",
            "description": "Request body (text, or a JSON object/array that will be serialized)",
            "required": False,
            "default": "",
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
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True if the request completed (any HTTP status)", "required": True},
        {"name": "ok", "type": "boolean", "description": "True if the HTTP status was 2xx", "required": False},
        {"name": "status", "type": "integer", "description": "HTTP status code", "required": False},
        {"name": "method", "type": "string", "description": "HTTP method sent", "required": False},
        {"name": "url", "type": "string", "description": "Fully resolved request URL", "required": False},
        {"name": "final_url", "type": "string", "description": "Final URL after redirects", "required": False},
        {"name": "content_type", "type": "string", "description": "Response Content-Type", "required": False},
        {"name": "body", "type": "string", "description": "Response body (text/JSON preview, truncated)", "required": False},
        {"name": "body_bytes_read", "type": "integer", "description": "Bytes read from the body", "required": False},
        {"name": "truncated", "type": "boolean", "description": "Whether the body was truncated", "required": False},
        {"name": "error", "type": "string", "description": "Error or policy message when blocked/failed", "required": False},
    ],
    "config_schema": [
        {
            "name": "base_url",
            "type": "string",
            "label": "Base URL",
            "description": "Default API base URL, e.g. https://api.example.com/v1 (can be overridden per call).",
            "required": False,
            "default": "",
        },
        {
            "name": "headers",
            "type": "string",
            "label": "Default Headers",
            "description": 'JSON object of headers sent on every call, e.g. {"Authorization": "Bearer ..."}.',
            "required": False,
            "default": "",
        },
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
