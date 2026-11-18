MANIFEST = {
    "app_id": "task_board",
    "name": "Task Board",
    "description": (
        "Per-agent checklist held in tab state: add/done/remove/clear steps "
        "with a live progress view (no filesystem, no DB, no network)."
    ),
    "version": "1.0.0",
    "author": "dept/mem",
    "icon": "✅",
    "parameters": [
        {"name": "op", "type": "string", "description": "show|add|done|remove|clear (default show).", "required": False, "default": "show", "enum": ["show", "add", "done", "remove", "clear"]},
        {"name": "task", "type": "string", "description": "Step text for op=add.", "required": False},
        {"name": "index", "type": "integer", "description": "1-based step number for op=done/remove.", "required": False},
        {"name": "tasks", "type": "list", "description": "Seed [{text, done}] list when opening/init.", "required": False},
        {"name": "title", "type": "string", "description": "Board title (default Plan).", "required": False, "default": "Plan"},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "title", "type": "string", "description": "Board title.", "required": False},
        {"name": "tasks", "type": "list", "description": "Current [{text, done}] steps.", "required": True},
        {"name": "total", "type": "integer", "description": "Number of steps.", "required": True},
        {"name": "done_count", "type": "integer", "description": "Steps marked done.", "required": True},
        {"name": "next_text", "type": "string", "description": "Text of the first undone step (empty when all done).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when the board was capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on an invalid op/index or empty task text.", "required": False},
    ],
    "config_schema": [
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Max steps per board (1-50).", "required": False, "default": 50},
        {"name": "max_step_chars", "type": "integer", "label": "Max Step Chars", "description": "Max chars per step (1-200).", "required": False, "default": 200},
    ],
    "timeout_seconds": 10,
}
