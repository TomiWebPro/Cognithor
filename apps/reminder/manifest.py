MANIFEST = {
    "app_id": "reminder",
    "name": "Reminder",
    "description": (
        "Thin, human-friendly UX over the built-in alarm system. Set a one-shot "
        "reminder with natural time like 'in: 10m' (or '2h 30m', 'in: 30s', "
        "'at: <ISO datetime>'), list pending/fired reminders, check what has "
        "come due, or cancel one. Reminders are stored as tagged agent alarms, "
        "so they ring through the same alarm path as every other alarm."
    ),
    "version": "1.0.0",
    "author": "dept/mem",
    "icon": "🔔",
    "parameters": [
        {
            "name": "action",
            "type": "string",
            "description": "One of: set (default), list, check, cancel",
            "required": False,
            "default": "set",
            "enum": ["set", "list", "check", "cancel"],
        },
        {
            "name": "in",
            "type": "string",
            "description": "Delay from now, e.g. '10m', '2h 30m', '30s', '1d' (or 'in: 10m' phrasing)",
            "required": False,
            "default": "",
        },
        {
            "name": "at",
            "type": "string",
            "description": "Absolute agent-clock ISO datetime (alternative to 'in')",
            "required": False,
            "default": "",
        },
        {
            "name": "message",
            "type": "string",
            "description": "Reminder text (required for set)",
            "required": False,
            "default": "",
        },
        {
            "name": "alarm_id",
            "type": "string",
            "description": "Alarm id for cancel",
            "required": False,
            "default": "",
        },
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the action completed", "required": True},
        {"name": "action", "type": "string", "description": "Action performed", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent owning the reminders", "required": False},
        {"name": "alarm_id", "type": "string", "description": "Alarm id of a created/cancelled reminder", "required": False},
        {"name": "message", "type": "string", "description": "Reminder text (prefix stripped)", "required": False},
        {"name": "due_at", "type": "string", "description": "Agent-clock time the reminder is due", "required": False},
        {"name": "seconds_until", "type": "integer", "description": "Seconds from now until the reminder fires", "required": False},
        {"name": "reminders", "type": "list", "description": "Reminder summaries (list/check)", "required": False},
        {"name": "reminder_count", "type": "integer", "description": "Number of reminders returned", "required": False},
        {"name": "fired", "type": "list", "description": "Reminders that have come due (check)", "required": False},
        {"name": "fired_count", "type": "integer", "description": "Number of reminders that came due", "required": False},
        {"name": "next_in_seconds", "type": "integer", "description": "Seconds until the next pending reminder", "required": False},
        {"name": "agent_time", "type": "string", "description": "Agent clock time at execution", "required": False},
        {"name": "error", "type": "string", "description": "Error message when unsuccessful", "required": False},
    ],
    "config_schema": [
        {
            "name": "max_reminders",
            "type": "integer",
            "label": "Max Reminders Per Agent",
            "description": "Hard cap on pending reminders per agent (1-100).",
            "required": False,
            "default": 50,
        },
        {
            "name": "max_message_chars",
            "type": "integer",
            "label": "Max Message Chars",
            "description": "Hard cap on reminder text length (40-2000).",
            "required": False,
            "default": 300,
        },
        {
            "name": "max_wait_seconds",
            "type": "integer",
            "label": "Max Wait Seconds",
            "description": "Upper bound on the emitted _wait_seconds hint (1-3600).",
            "required": False,
            "default": 300,
        },
    ],
    "timeout_seconds": 10,
}
