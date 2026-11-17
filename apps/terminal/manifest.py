MANIFEST = {
    "app_id": "terminal",
    "name": "Terminal",
    "description": "Execute allowlisted commands on the local system (safe-by-default, no shell). "
                   "Allowed binaries: cat, date, echo, ls, pwd, uname, whoami. "
                   "Commands are tokenized with shlex and run with shell=False; no shell metacharacters/chaining/redirection/newlines, "
                   "no path-prefixed binaries or general-purpose interpreters. "
                   "Guardrails: max 1024 chars/32 args, timeout capped at 60000ms, stdout/stderr truncated.",
    "version": "1.0.2",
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
