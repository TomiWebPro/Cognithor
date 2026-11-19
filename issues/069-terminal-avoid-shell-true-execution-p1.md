# [P1] `terminal` executes allowlisted commands via `shell=True` despite no-shell policy

- Status: done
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
- Oldest open P0/P1 security issue (Found 2026-11-17, #069). On inspection the hardening it asks for is already present in the checked-out tree: `apps/terminal/handler.py::_validate_and_tokenize_command` rejects shell metacharacters/newlines, tokenizes via `shlex.split`, rejects path-prefixed and non-allowlisted binaries, and `execute_command` runs `subprocess.run(argv, shell=False, ...)` with the existing allowlist, 60000ms timeout cap and stdout/stderr truncation. This lineage landed in checkpoint `f83f747`; only the Status/Builder-notes closeout was stale, so no code change was warranted (no churn, capability unchanged).
- Verified via the simulator dispatch path (`tests/app_check.py::dispatch` -> `sim_agent_service.simulator._dispatch`, the same contract as `python main.py -s`): allowed bare commands `echo hello from terminal`, `pwd`, `date -u`, `uname -s`, `whoami`, `echo 'quoted arg'`, `ls -1 /tmp/opencode` all executed as real argv with shell=False (exit 0, correct stdout) and rendered in the terminal tab/context. Forbidden inputs `echo hi; whoami`, `echo hi && whoami`, `echo hi | cat`, `echo hi > /tmp/opencode/obs069_pwn`, backtick/subshell (`` `whoami` `` / `$(whoami)`), embedded newline, `python3 -c ...`, `/bin/echo`, `./echo` and `echo $HOME` were all rejected with the metacharacter/path-prefix policy error (exit -1, no execution). Canary `/tmp/opencode/obs069_pwn` was NOT created — no shell interpretation or side effects.
- Full smoke: `python3 tests/sim_observe.py` exit 0 with `manifest terminal: OK` and `### terminal echo: exit=0 stdout='hello'`; session ended `OBSERVE SESSION COMPLETE`.
- Commit: `fix: 069-terminal-avoid-shell-true-execution-p1` (issue closeout only). No app/core dirs or other issues touched; no new issues/apps created.
