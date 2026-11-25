MANIFEST = {
    "app_id": "workflow",
    "name": "Workflow",
    "description": (
        "Compose a multi-app pipeline and fan it out into staged tabs via "
        "_open_tabs. The built-in 'search -> read -> edit -> test' recipe opens "
        "one tab per stage (file_search, read_from_file, edit_file, terminal) "
        "pre-filled with the agent's arguments so a human can step through the "
        "whole chain in the simulator. Custom step lists are also accepted. "
        "Step count, string lengths and interface size are capped."
    ),
    "version": "1.0.0",
    "author": "system",
    "icon": "🔗",
    "parameters": [
        {
            "name": "recipe",
            "type": "string",
            "description": "Named recipe to run, or 'custom' to use stepsJson",
            "required": False,
            "default": "search_read_edit_test",
            "enum": ["search_read_edit_test", "custom"],
        },
        {
            "name": "query",
            "type": "string",
            "description": "Search query for the search stage",
            "required": False,
            "default": "",
        },
        {
            "name": "searchPath",
            "type": "string",
            "description": "Directory to search (defaults to configured default_path)",
            "required": False,
            "default": "",
        },
        {
            "name": "filePath",
            "type": "string",
            "description": "Target file for the read/edit stages",
            "required": False,
            "default": "",
        },
        {
            "name": "oldString",
            "type": "string",
            "description": "Text to replace in the edit stage",
            "required": False,
            "default": "",
        },
        {
            "name": "newString",
            "type": "string",
            "description": "Replacement text for the edit stage",
            "required": False,
            "default": "",
        },
        {
            "name": "testCommand",
            "type": "string",
            "description": "Command for the terminal test stage",
            "required": False,
            "default": "",
        },
        {
            "name": "stepsJson",
            "type": "string",
            "description": "Custom steps as a JSON list of {app_id, tab_label?, params?} (recipe=custom)",
            "required": False,
            "default": "",
        },
        {
            "name": "maxSteps",
            "type": "integer",
            "description": "Maximum tabs to fan out (hard cap 8)",
            "required": False,
            "default": 8,
        },
        {
            "name": "maxChars",
            "type": "integer",
            "description": "Max characters in the returned plan text (hard cap 12000)",
            "required": False,
            "default": 6000,
        },
        {
            "name": "timeout_seconds",
            "type": "integer",
            "description": "Soft wall-clock budget for building the fan-out in seconds (hard cap 60)",
            "required": False,
            "default": 10,
        },
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the recipe was fanned out", "required": True},
        {"name": "recipe", "type": "string", "description": "Recipe that was run", "required": False},
        {"name": "steps", "type": "array", "description": "List of {index, app_id, tab_label} opened", "required": False},
        {"name": "rejected", "type": "array", "description": "Custom stages rejected by config/validation, each {index, app_id, reason}", "required": False},
        {"name": "step_count", "type": "integer", "description": "Number of tabs opened", "required": False},
        {"name": "opened_tabs", "type": "integer", "description": "Number of tabs opened (same as step_count)", "required": False},
        {"name": "plan", "type": "string", "description": "Compact, tab-readable recipe plan", "required": False},
        {"name": "truncated", "type": "boolean", "description": "Whether the fan-out/plan was capped", "required": False},
        {"name": "error", "type": "string", "description": "Error message when the recipe could not be built", "required": False},
    ],
    "config_schema": [
        {
            "name": "default_path",
            "type": "string",
            "label": "Default Workspace Path",
            "description": "Fallback for searchPath/filePath when not supplied in the recipe.",
            "required": False,
            "default": "",
        },
    ],
}
