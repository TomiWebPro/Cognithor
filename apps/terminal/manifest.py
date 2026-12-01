MANIFEST = {
    "app_id": "terminal",
    "name": "Terminal",
    "description": "Execute local commands under a per-agent tunable policy (safe by default). "
                   "Prefer dedicated apps for real work: read_from_file (read files), list_directory (list dirs), "
                   "file_search (find files), code_grep (search contents), code_outline (map code), git (status/diff/log/commit), "
                   "text_diff (diff), python_sandbox (calculations), edit_file/write_to_file/patch_apply (changes). "
                   "Use terminal only for allowlisted system inspection and commands those apps do not cover; "
                   "the app returns a preferred_app/hint when a raw command has a better dedicated alternative. "
                   "mode=safe keeps the hardened v1 behavior: allowlist (cat, date, echo, ls, pwd, uname, whoami), "
                   "shlex tokenization, shell=False, no metacharacters/chaining/redirection, and a filesystem jail for cwd and cat/ls "
                   "path arguments (rooted at allowed_roots/fs_allow_roots, default workspace + temp). "
                   "mode=extended keeps the jail and adds extra_binaries path-confined file readers "
                   "(e.g. git, head, grep, sed — every path operand is resolved inside the jail); "
                   "shells, interpreters and build runners (bash, python3, pytest, make, npm, cargo, go, ...) "
                   "cannot be confined by argument inspection and are refused while the jail is on (#556). "
                   "Development commands (#345: pytest, linters, compilers, build tools) run in "
                   "mode=unrestricted, which accepts any binary, enables a real /bin/sh by default and reports "
                   "the path jail as off (truthfully — sandbox:false on every result). Scope them with working_dir, "
                   "max_timeout_ms / max_output_chars caps, and confirmation for state-changing commands; "
                   "the result and the tab always report mode/shell/sandbox so the operator sees the boundary. "
                   "Every knob is tunable: allow_shell, sandbox_filesystem, working_dir, max_output_chars, max_timeout_ms. "
                   "Guardrails: command/arg limits per mode, timeout capped (default 60000ms, max 600000ms), stdout/stderr capped (default 4000 chars).",
    "version": "2.0.0",
    "author": "system",
    "icon": "💻",
    "parameters": [
        {
            "name": "command",
            "type": "string",
            "description": "Command to execute. safe/extended: must start with an allowed binary, safely tokenized, no shell metacharacters unless allow_shell is on. unrestricted: any command.",
            "required": True,
        },
        {
            "name": "timeout",
            "type": "integer",
            "description": "Timeout in milliseconds (capped by the config max_timeout_ms, default 60000).",
            "required": False,
            "default": 30000,
        },
    ],
    "outputs": [
        {
            "name": "stdout",
            "type": "string",
            "description": "Standard output from the command (capped).",
            "required": False,
        },
        {
            "name": "stderr",
            "type": "string",
            "description": "Standard error from the command (capped).",
            "required": False,
        },
        {
            "name": "exit_code",
            "type": "integer",
            "description": "Exit code of the command.",
            "required": True,
        },
        {
            "name": "mode",
            "type": "string",
            "description": "Effective policy mode: safe | extended | unrestricted.",
            "required": False,
        },
        {
            "name": "shell",
            "type": "boolean",
            "description": "Whether the command ran through /bin/sh.",
            "required": False,
        },
        {
            "name": "sandbox",
            "type": "boolean",
            "description": "Whether the filesystem path jail was enforced for this call.",
            "required": False,
        },
        {
            "name": "preferred_app",
            "type": "string",
            "description": "Dedicated app that better covers this command (e.g. read_from_file for cat), when one exists.",
            "required": False,
        },
        {
            "name": "hint",
            "type": "string",
            "description": "Soft steering message telling the agent to prefer preferred_app instead of the raw command.",
            "required": False,
        },
    ],
    "config_schema": [
        {
            "name": "mode",
            "type": "string",
            "label": "Execution Mode",
            "description": "Policy preset: safe (built-in allowlist, no shell, fs jail) | extended (allowlist + extra_binaries, fs jail) | unrestricted (any binary, shell on, no fs jail). Default safe.",
            "required": False,
            "default": "safe",
        },
        {
            "name": "allowed_binaries",
            "type": "string",
            "label": "Allowed Binaries",
            "description": "Comma/space-separated names (or absolute paths) that REPLACE the built-in safe allowlist. Ignored in unrestricted mode. Example: git,head,grep. Shells/interpreters/build runners (bash, python3, pytest, make, ...) cannot be jailed — use mode=unrestricted for those.",
            "required": False,
            "default": "",
        },
        {
            "name": "extra_binaries",
            "type": "string",
            "label": "Extra Binaries",
            "description": "Comma/space-separated binaries ADDED to the allowlist in safe/extended mode. Example: git,head,grep,sed. Build runners and interpreters cannot be jailed — use mode=unrestricted for those.",
            "required": False,
            "default": "",
        },
        {
            "name": "allow_shell",
            "type": "boolean",
            "label": "Allow Shell",
            "description": "Run through /bin/sh so pipes, redirection, chaining and substitution work. This also disables the filesystem path sandbox and means the allowlist no longer constrains commands inside a pipeline. Default false (true in unrestricted).",
            "required": False,
            "default": False,
        },
        {
            "name": "sandbox_filesystem",
            "type": "boolean",
            "label": "Sandbox Filesystem",
            "description": "Confine cwd and path arguments to allowed_roots/fs_allow_roots (default: workspace-only). Default true, forced off when allow_shell=true or mode=unrestricted — the result then truthfully reports sandbox:false, never a jail that is not applied.",
            "required": False,
            "default": True,
        },
        {
            "name": "working_dir",
            "type": "string",
            "label": "Working Directory",
            "description": "Working directory for commands. With the sandbox on it must resolve under allowed_roots; with the sandbox off any existing directory is accepted. Defaults to the first allowed root (or the process cwd when the sandbox is off).",
            "required": False,
            "default": "",
        },
        {
            "name": "max_output_chars",
            "type": "integer",
            "label": "Max Output Chars",
            "description": "Per-stream stdout/stderr cap (1-200000, default 4000).",
            "required": False,
            "default": 4000,
        },
        {
            "name": "max_timeout_ms",
            "type": "integer",
            "label": "Max Timeout (ms)",
            "description": "Upper bound for the per-call timeout (1-600000, default 60000).",
            "required": False,
            "default": 60000,
        },
    ],
}
