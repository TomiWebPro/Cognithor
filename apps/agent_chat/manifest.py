MANIFEST = {
    "app_id": "agent_chat",
    "name": "Agent Chat",
    "description": (
        "Ephemeral agent-to-agent short-message channel: send addressed pings, "
        "poll since last_id with a turn-driven wait hint, clear own history. "
        "Tab-state + one app-owned table, offline, no network."
    ),
    "version": "1.0.0",
    "author": "dept/mem",
    "icon": "💬",
    "parameters": [
        {"name": "op", "type": "string", "description": "send|poll|clear (default poll).", "required": False, "default": "poll", "enum": ["send", "poll", "clear"]},
        {"name": "to", "type": "string", "description": "Recipient agent_id for op=send.", "required": False},
        {"name": "body", "type": "string", "description": "Short message text for op=send.", "required": False},
        {"name": "last_id", "type": "string", "description": "Return only messages newer than this cursor for op=poll (empty = latest).", "required": False},
        {"name": "max_rows", "type": "integer", "description": "Max messages returned per poll (1-50, default 20).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per-message char cap in the rendered transcript (1-500, default 400).", "required": False, "default": 400},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "id", "type": "string", "description": "Message id created for op=send.", "required": False},
        {"name": "messages", "type": "list", "description": "Capped [{id,from,body,created_at}] rows in chat order (recipient=self only).", "required": False},
        {"name": "last_id", "type": "string", "description": "Newest message id seen — pass back as last_id on the next poll.", "required": False},
        {"name": "new_count", "type": "integer", "description": "Messages newer than the supplied last_id.", "required": True},
        {"name": "wait_hint", "type": "string", "description": "Turn-driven wait hint emitted when a poll finds nothing new.", "required": False},
        {"name": "cleared", "type": "integer", "description": "Rows removed by op=clear.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when rows/chars were capped or oldest rows pruned.", "required": False},
        {"name": "error", "type": "string", "description": "Error on invalid op/recipient/body or full inbox.", "required": False},
    ],
    "config_schema": [
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Max messages returned per poll (1-50).", "required": False, "default": 20},
        {"name": "max_body_chars", "type": "integer", "label": "Max Body Chars", "description": "Max stored message chars (1-500).", "required": False, "default": 400},
        {"name": "max_kept", "type": "integer", "label": "Max Kept", "description": "Max stored messages per recipient (1-200).", "required": False, "default": 100},
        {"name": "max_total_rows", "type": "integer", "label": "Max Total Rows", "description": "Global ceiling on stored messages across all recipients (1-5000).", "required": False, "default": 1000},
        {"name": "poll_wait_seconds", "type": "integer", "label": "Poll Wait Seconds", "description": "Capped wait hint on an empty poll (1-300).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per rendered message-body char cap (1-500).", "required": False, "default": 400},
    ],
    "timeout_seconds": 10,
}
