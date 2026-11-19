MANIFEST = {
    "app_id": "notify",
    "name": "Notify",
    "description": (
        "Capped webhook outbox that lets agent results (e.g. wait/alarm output) "
        "leave the box. `send` queues a message; `flush` POSTs pending entries "
        "to the configured webhook with timeouts, response caps and a "
        "destination guard (every HTTP redirect target is re-validated before "
        "it is followed, blocking SSRF to private/loopback/metadata hosts); "
        "`list`/`clear` inspect or prune the outbox. SMTP "
        "delivery is a queued shared-helper request, not implemented here."
    ),
    "version": "1.0.1",
    "author": "dept/mem",
    "icon": "📤",
    "parameters": [
        {
            "name": "action",
            "type": "string",
            "description": "One of: send (default), list, flush, clear",
            "required": False,
            "default": "send",
            "enum": ["send", "list", "flush", "clear"],
        },
        {
            "name": "message",
            "type": "string",
            "description": "Message text to enqueue for send",
            "required": False,
            "default": "",
        },
        {
            "name": "title",
            "type": "string",
            "description": "Optional title for the queued message",
            "required": False,
            "default": "",
        },
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the action completed", "required": True},
        {"name": "action", "type": "string", "description": "Action performed", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent owning the outbox", "required": False},
        {"name": "id", "type": "string", "description": "Id of a newly queued message", "required": False},
        {"name": "queued", "type": "boolean", "description": "True when a message was enqueued", "required": False},
        {"name": "outbox", "type": "list", "description": "Outbox entries (list)", "required": False},
        {"name": "outbox_count", "type": "integer", "description": "Entries currently stored", "required": False},
        {"name": "delivered", "type": "integer", "description": "Entries delivered by flush", "required": False},
        {"name": "failed", "type": "integer", "description": "Entries that failed to deliver", "required": False},
        {"name": "cleared", "type": "integer", "description": "Entries removed by clear", "required": False},
        {"name": "webhook_configured", "type": "boolean", "description": "Whether a webhook URL is configured", "required": False},
        {"name": "error", "type": "string", "description": "Error message when unsuccessful", "required": False},
    ],
    "config_schema": [
        {
            "name": "webhook_url",
            "type": "string",
            "label": "Webhook URL",
            "description": "HTTP(S) endpoint that receives queued messages as JSON POSTs.",
            "required": False,
            "default": "",
        },
        {
            "name": "api_key",
            "type": "password",
            "label": "API Key",
            "description": "Optional bearer token sent as Authorization header.",
            "required": False,
            "default": "",
        },
        {
            "name": "timeout_seconds",
            "type": "integer",
            "label": "Timeout Seconds",
            "description": "Per-request timeout for webhook delivery (1-30).",
            "required": False,
            "default": 5,
        },
        {
            "name": "max_body_chars",
            "type": "integer",
            "label": "Max Body Chars",
            "description": "Cap on message text and on the recorded response body (40-8000).",
            "required": False,
            "default": 2000,
        },
        {
            "name": "max_queue",
            "type": "integer",
            "label": "Max Queue Per Agent",
            "description": "Hard cap on stored outbox entries per agent (1-200).",
            "required": False,
            "default": 50,
        },
        {
            "name": "max_flush",
            "type": "integer",
            "label": "Max Flush Per Run",
            "description": "Hard cap on entries delivered in one flush (1-20).",
            "required": False,
            "default": 5,
        },
        {
            "name": "allow_private",
            "type": "boolean",
            "label": "Allow Private Destinations",
            "description": "Explicit opt-in to POST to loopback/private webhook hosts (off by default).",
            "required": False,
            "default": False,
        },
    ],
    "timeout_seconds": 10,
}
