# [P1] `terminal` executes allowlisted commands via `shell=True` despite no-shell policy

- Status: open
- Area: security
- Found: 2026-11-17 by cognithor-audit (run #current)
- App/core paths:
  - `apps/terminal/handler.py:10-31` (`ALLOWED_BINARIES`, `_FORBIDDEN_CHARS`, `_validate_command`)
  - `apps/terminal/handler.py:55-109` (`execute_command` runs validated command with `shell=True`)
  - `apps/terminal/manifest.py:4-16` (documents allowlisted, no-metacharacter shell command policy)
  - Related closed/open context: `issues/002-terminal-shell-no-allowlist-p0.md`, `issues/009-terminal-python3-allowlist-permits-arbitrary-code-p1.md`

## Problem
The terminal app enforces an allowlist and rejects shell metacharacters/newlines, but still invokes the system shell:

```python
# apps/terminal/handler.py:71-78
result = subprocess.run(
    command,
    shell=True,
    capture_output=True,
    text=True,
    timeout=timeout_seconds,
)
```

Safety therefore depends entirely on the regex/allowlist validator. `shell=True` keeps shell parsing/expansion semantics in the execution path even though the manifest/policy states "allowlist only, no chaining/redirection" and no shell features are needed for the supported commands.

## Why it matters (vision link)
`VISION.md`: "Safe by default: `terminal` jailed, network calls capped, timeouts enforced..." and `agent.md` treat command execution safety as core to the harness contract. Removing the shell interpreter from the allowlisted path reduces attack surface and makes the security property structural (argv exec) rather than purely filter-dependent. (Inventive hardening not explicitly requested.)

## Suggested fix
One-session app-level hardening, preserving observable behavior for allowed commands:
1. After validation, parse the command into argv (e.g. `shlex.split`) and execute with `subprocess.run(argv, shell=False, capture_output=True, text=True, timeout=...)`.
2. Keep the existing allowlist, forbidden-character checks, timeout cap, and output truncation semantics unchanged; reject inputs that cannot be safely tokenized.
3. Ensure `python3`-specific restrictions from existing policy/issues remain intact (do not expand capability). Manually observe via `python main.py -s` that allowed commands (`echo`, `ls`, `pwd`, `date`, etc.) behave the same and forbidden/chained inputs are still rejected.

## Builder notes
(leave empty; builder fills in what it did + commit)
