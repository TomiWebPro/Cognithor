MANIFEST = {
    "app_id": "python_sandbox",
    "name": "Python Sandbox",
    "description": "Execute short Python snippets in a restricted child interpreter. No open(), no os/sys/subprocess/network imports, "
                   "no file reads outside the standard library, no dunder introspection (object-escape gadgets blocked), "
                   "scrubbed environment, no file writes, no forking, CPU/memory limits, wall-clock timeout and stdout cap. "
                   "Use print(...) for output. State-changing execution requires confirm=true. "
                   "Useful for deterministic calculations the agent can observe through a tab.",
    "version": "1.1.0",
    "author": "system",
    "icon": "🐍",
    "parameters": [
        {
            "name": "code",
            "type": "string",
            "description": "Python source to run (restricted builtins; use print for output)",
            "required": True,
        },
        {
            "name": "confirm",
            "type": "boolean",
            "description": "Must be true to execute code (state-change confirmation gate)",
            "required": False,
            "default": False,
        },
        {
            "name": "timeout_ms",
            "type": "integer",
            "description": "Wall-clock timeout in milliseconds (capped by per-agent max_timeout_ms, default 10000)",
            "required": False,
            "default": 3000,
        },
        {
            "name": "max_lines",
            "type": "integer",
            "description": "Maximum output lines shown (1-200)",
            "required": False,
            "default": 50,
        },
        {
            "name": "max_chars",
            "type": "integer",
            "description": "Maximum output characters (capped by per-agent max_output_chars, default 8000)",
            "required": False,
            "default": 4000,
        },
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the snippet ran without error/timeout", "required": True},
        {"name": "stdout", "type": "string", "description": "Capped combined stdout/stderr output", "required": False},
        {"name": "exit_code", "type": "integer", "description": "Sandbox process exit code (3 = snippet raised)", "required": False},
        {"name": "timed_out", "type": "boolean", "description": "True if the wall-clock/CPU limit fired", "required": False},
        {"name": "truncated", "type": "boolean", "description": "Whether output was capped", "required": False},
        {"name": "lines", "type": "integer", "description": "Total output lines before capping", "required": False},
        {"name": "chars", "type": "integer", "description": "Total output characters before capping", "required": False},
        {"name": "error", "type": "string", "description": "Error/policy message on failure", "required": False},
    ],
    "requires_confirmation": True,
    "timeout_seconds": 30,
    "config_schema": [
        {
            "name": "default_timeout_ms",
            "type": "integer",
            "label": "Default Timeout (ms)",
            "description": "Timeout used when a command does not supply one.",
            "required": False,
            "default": 3000,
        },
        {
            "name": "max_timeout_ms",
            "type": "integer",
            "label": "Max Timeout (ms)",
            "description": "Hard cap for timeout_ms (max 30000).",
            "required": False,
            "default": 10000,
        },
        {
            "name": "max_output_chars",
            "type": "integer",
            "label": "Max Output Chars",
            "description": "Hard cap for returned/visible output characters (max 16000).",
            "required": False,
            "default": 8000,
        },
    ],
}
