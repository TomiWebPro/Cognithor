MANIFEST = {
    "app_id": "terminal",
    "name": "Terminal",
    "description": "Execute allowlisted commands on the local system (safe-by-default, no shell). "
                   "Allowed binaries: cat, date, echo, ls, pwd, uname, whoami. "
                   "Commands are tokenized with shlex and run with shell=False; no shell metacharacters/chaining/redirection/newlines, "
                   "no path-prefixed binaries or general-purpose interpreters. "
                   "Filesystem jail: the child runs with cwd confined to the workspace and all path arguments to cat/ls are resolved "
                   "through the shared path guard — absolute paths, traversal and symlink escapes outside the allowed roots are denied "
                   "with a clear error. Allowed roots come from the per-agent config keys fs_allow_roots/allowed_roots (comma/newline "
                   "string or list), defaulting to the workspace (cwd) plus the system temp dir. "
                   "Guardrails: max 1024 chars/32 args, timeout capped at 60000ms, stdout/stderr truncated.",
    "version": "1.1.0",
    "author": "system",
    "icon": "💻",
    "parameters": [
        {
            "name": "command",
            "type": "string",
            "description": "Command to execute (must start with an allowed binary; safely tokenized, no shell metacharacters)",
            "required": True,
        },
        {
            "name": "timeout",
            "type": "integer",
            "description": "Timeout in milliseconds (capped at 60000)",
            "required": False,
            "default": 30000,
        },
    ],
    "outputs": [
        {
            "name": "stdout",
            "type": "string",
            "description": "Standard output from the command",
            "required": False,
        },
        {
            "name": "stderr",
            "type": "string",
            "description": "Standard error from the command",
            "required": False,
        },
        {
            "name": "exit_code",
            "type": "integer",
            "description": "Exit code of the command",
            "required": True,
        },
    ],
}
