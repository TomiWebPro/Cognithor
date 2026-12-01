MANIFEST = {
    "app_id": "workflow",
    "name": "Workflow",
    "description": (
        "Compose a multi-app pipeline. mode='stage' (default) fans the steps out "
        "into staged tabs via _open_tabs for human rehearsal (built-in "
        "'search -> read -> edit -> test' recipe, or custom stepsJson). "
        "mode='run' is an explicit bounded executor: recipe=custom steps run "
        "sequentially in order through the already-installed app handlers, "
        "earlier results bind into later params via {{label.field}} or "
        "{{step_index.field}}, and every step reports status/summary/duration. "
        "Run mode is sequential (no parallel), never recurses into workflow, "
        "never applies a step's nested _open_tabs/_update_tabs (only the "
        "workflow tab records capped outcomes), never touches shell/core, and "
        "caps steps, strings, rows and time."
    ),
    "version": "1.1.0",
    "author": "system",
    "icon": "🔗",
    "parameters": [
        {
            "name": "mode",
            "type": "string",
            "description": (
                "'stage' (default) opens one tab per step for human rehearsal; "
                "'run' executes the step list in order and binds earlier outputs "
                "into later params. 'run' requires recipe='custom'."
            ),
            "required": False,
            "default": "stage",
            "enum": ["stage", "run"],
        },
        {
            "name": "recipe",
            "type": "string",
            "description": "Named recipe to run, or 'custom' to use stepsJson (required for mode=run)",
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
            "description": "Command for the terminal test stage (e.g. pytest -q). Dev-toolchain commands (pytest, make, npm, ...) are refused under the terminal filesystem jail — run the test stage with terminal mode=unrestricted + working_dir set (jail honestly reported as off), keeping timeout/output caps.",
            "required": False,
            "default": "",
        },
        {
            "name": "stepsJson",
            "type": "string",
            "description": (
                "JSON list of {app_id, params?, label?} steps in run order. "
                "mode='run' binds earlier results with {{label.field}} or "
                "{{step_index.field}} tokens (1-based; unresolved tokens fail "
                "the step). In stage mode 'tab_label' is accepted as the label."
            ),
            "required": False,
            "default": "",
        },
        {
            "name": "stopOnError",
            "type": "boolean",
            "description": "mode=run: stop and skip the remaining steps after the first failure (default true)",
            "required": False,
            "default": True,
        },
        {
            "name": "maxSteps",
            "type": "integer",
            "description": "Maximum steps to stage or execute (hard cap 8)",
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
            "description": (
                "Soft wall-clock budget in seconds (hard cap 60). Stage mode "
                "bounds plan building; run mode checks it before each step "
                "(a handler already running is not interrupted)."
            ),
            "required": False,
            "default": 10,
        },
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the recipe was fanned out (stage) or every executed step succeeded (run)", "required": True},
        {"name": "mode", "type": "string", "description": "Present in run results: 'run'", "required": False},
        {"name": "recipe", "type": "string", "description": "Recipe that was run", "required": False},
        {"name": "steps", "type": "array", "description": "Stage: {index, app_id, tab_label} staged. Run: {index, label, app_id, status(ok|error|skipped), result_summary, duration_ms}", "required": False},
        {"name": "executed_count", "type": "integer", "description": "Run: steps actually attempted (ok + error)", "required": False},
        {"name": "first_failure", "type": "object", "description": "Run: first failing step {index, label, app_id, error}, or null", "required": False},
        {"name": "next_step_hints", "type": "array", "description": "Run: capped ready-to-paste {kind, index, label, command, app_id, action} hints for retry/next", "required": False},
        {"name": "rejected", "type": "array", "description": "Steps rejected by config/validation, each {index, app_id, reason}", "required": False},
        {"name": "step_count", "type": "integer", "description": "Number of steps staged/executed", "required": False},
        {"name": "opened_tabs", "type": "integer", "description": "Stage: number of tabs opened (same as step_count)", "required": False},
        {"name": "dropped_steps", "type": "integer", "description": "Run: steps not attempted because maxSteps truncated the list", "required": False},
        {"name": "plan", "type": "string", "description": "Compact, tab-readable recipe plan", "required": False},
        {"name": "truncated", "type": "boolean", "description": "Whether steps/strings/time budget were capped", "required": False},
        {"name": "error", "type": "string", "description": "Error message when the recipe could not be built or a run failed", "required": False},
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
