MANIFEST = {
    "app_id": "agent_mail",
    "name": "Agent Mail",
    "description": (
        "Async agent-to-agent delegation bus: send addressed subject/body "
        "messages on threads, list inbox/sent, read, ack acceptance, reply. "
        "Tab-state + one app-owned table, offline, no network."
    ),
    "version": "1.0.0",
    "author": "dept/mem",
    "icon": "✉️",
    "parameters": [
        {"name": "op", "type": "string", "description": "send|inbox|sent|read|ack|reply|delete|clear (default inbox).", "required": False, "default": "inbox", "enum": ["send", "inbox", "sent", "read", "ack", "reply", "delete", "clear"]},
        {"name": "to", "type": "string", "description": "Recipient agent_id for op=send/reply.", "required": False},
        {"name": "subject", "type": "string", "description": "Subject for op=send.", "required": False},
        {"name": "body", "type": "string", "description": "Body for op=send/reply.", "required": False},
        {"name": "thread", "type": "string", "description": "Thread id to continue (else a new thread is started).", "required": False},
        {"name": "id", "type": "string", "description": "Message id for op=read/ack/delete/reply; with op=send, the message being forwarded (keeps its thread).", "required": False},
        {"name": "max_rows", "type": "integer", "description": "Max rows listed (1-50, default 20).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per subject/body char cap (1-2000, default 2000).", "required": False, "default": 2000},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "id", "type": "string", "description": "Message id created/acted on.", "required": False},
        {"name": "thread", "type": "string", "description": "Thread id of the message.", "required": False},
        {"name": "messages", "type": "list", "description": "Capped [{id,from,to,subject,thread,status,created_at}] rows.", "required": False},
        {"name": "message", "type": "object", "description": "Full message for op=read.", "required": False},
        {"name": "unread_count", "type": "integer", "description": "Unread inbox messages for this agent.", "required": True},
        {"name": "task_params", "type": "string", "description": "Ready-to-paste task_board.add params sketch for a read delegation.", "required": False},
        {"name": "reply_params", "type": "string", "description": "Ready-to-paste agent_mail reply params sketch.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on invalid op/recipient/id or full inbox.", "required": False},
    ],
    "config_schema": [
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Max rows listed per call (1-50).", "required": False, "default": 20},
        {"name": "max_body_chars", "type": "integer", "label": "Max Body Chars", "description": "Max stored body chars (1-4000).", "required": False, "default": 2000},
        {"name": "max_inbox", "type": "integer", "label": "Max Inbox", "description": "Max stored messages per recipient (1-200).", "required": False, "default": 50},
        {"name": "max_total_rows", "type": "integer", "label": "Max Total Rows", "description": "Global ceiling on stored messages across all recipients (1-5000).", "required": False, "default": 1000},
    ],
    "timeout_seconds": 10,
}
