# [P1] Terminal allowlist still permits arbitrary code execution via `python3` under `shell=True`

- Status: done
- Area: security
- Found: 2026-11-16 by cognithor-audit (run #manual)
- App/core paths:
  - `apps/terminal/handler.py:10,15,20-34,66-73`
  - `apps/terminal/manifest.py:4-11,15-19`

## Problem
Issue 002 added a binary allowlist, but the effective policy is weaker than "safe by default / jailed":

```python
ALLOWED_BINARIES = {"echo", "ls", "pwd", "cat", "date", "whoami", "uname", "python3"}
_FORBIDDEN_CHARS = re.compile(r"[;|&><`$(){}\\]|\n|\r")
...
subprocess.run(command, shell=True, capture_output=True, text=True, timeout=timeout_seconds)
```

Allowing `python3` with spaces/quotes permitted (only metacharacters blocked) enables arbitrary Python programs, e.g. `python3 -c "import os,urllib.request;..."` or file/network/system operations from within the interpreter, bypassing the intended command-level confinement. Execution also still uses `shell=True` even though the command is validated as a single allowed binary prefix, which is unnecessary and keeps shell-parsing semantics in play.

## Why it matters (vision link)
VISION.md: "Safe by default: `terminal` jailed, network calls capped, timeouts enforced, confirmations honored, no secrets in code." and audit focus on "shell without allowlist, unbounded network fetch...". A nominal allowlist that includes a general-purpose interpreter does not provide meaningful safety boundaries.

## Suggested fix
Concrete one-session app-local hardening:
1. Revisit the allowlist: remove `python3` (and any other general interpreter) from default allowed binaries, or gate it behind an explicit opt-in config flag with a clear warning in manifest/docs.
2. Execute without the shell: parse validated argv with `shlex.split` and call `subprocess.run(argv, shell=False, ...)` so quoting/spacing cannot invoke shell behavior; reject commands that cannot be safely tokenized.
3. (Inventive, nobody asked for) Add a simple resource/output guardrail policy in manifest+handler: keep stdout/stderr truncation, and consider bounding argument count/length to reduce accidental context blowups from commands like `cat` on huge files (or document relying on existing truncation/caller discipline).
4. Update `apps/terminal/manifest.py` to reflect the tightened policy and smoke-test allowed/denied cases via `python main.py -s`.

## Builder notes
- Hardened `apps/terminal/handler.py`: removed `python3` from `ALLOWED_BINARIES`; added safe tokenization via `shlex.split` and execute with `subprocess.run(argv, shell=False, ...)`; reject empty/overlong/untokenizable commands and enforce arg guardrails (`_MAX_COMMAND_CHARS=1024`, `_MAX_ARGS=32`, `_MAX_ARG_CHARS=512`) while keeping existing timeout/output caps and truncation.
- Updated `apps/terminal/manifest.py` (v1.0.2): description/params now reflect shell=False, no interpreter binaries, tokenization and guardrails; allowed binaries list is `cat, date, echo, ls, pwd, uname, whoami`.
- Observed working: `python3 tests/sim_observe.py` completed (terminal echo still OK; manifest/catalog shows tightened policy). Also drove simulator-style flow via `dispatch`/`PYTHONPATH=tests`: open terminal, execute `echo hello from terminal` (success, exit 0), execute `python3 -c "print(1)"` (rejected), execute `ls -1` (success), and read full context showing updated tab/output and past actions. No queue/commit changes made.
