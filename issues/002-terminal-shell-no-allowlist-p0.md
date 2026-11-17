# [P0] Terminal app executes arbitrary shell (`shell=True`) with no allowlist/jail

- Status: done
- Area: security
- Found: 2026-11-16 by cognithor-audit (run #manual)
- App/core paths:
  - `apps/terminal/handler.py:9-52,71-87,99-117`
  - `apps/terminal/manifest.py:12-25`

## Problem
`apps/terminal/handler.py::execute_command` runs `subprocess.run(command, shell=True, capture_output=True, text=True, timeout=timeout_seconds)`. There is no command allowlist, denylist, sandbox/jail, working-directory confinement, or environment restrictions. Callers can set `timeout` (default 30000ms) via params; output is returned verbatim (stdout/stderr) and rendered without truncation in `generate_interface`, which can also bloat context.

Concrete refs:
- `apps/terminal/handler.py:13-18,19-52` (shell=True, timeout handling, error paths)
- `apps/terminal/manifest.py:12-25` (exposed `command`, `timeout` params)

## Why it matters (vision link)
VISION.md: “Safe by default: `terminal` jailed, network calls capped, timeouts enforced, confirmations honored, no secrets in code.” and security audit item “shell without allowlist”.

## Suggested fix
One session: define a minimal safe policy (e.g. allowlist of commands/subcommands or a jailed runner), enforce it in `execute_command` before `subprocess.run`, and reject disallowed commands with `success:false` and clear message. Keep timeout behavior but cap max timeout (e.g. <= 60s). Optionally truncate very large stdout/stderr in results/interface to reduce waste. Document the policy in `apps/terminal/manifest.py` description. Prefer an app-local guard first; only touch core if unavoidable (say why).

## Builder notes
- Implemented app-local safe policy in `apps/terminal/handler.py`: allowlist-only binaries (`cat,date,echo,ls,pwd,python3,uname,whoami`), rejects path-prefixed binaries and forbidden shell metacharacters/chaining/redirection/newlines before `subprocess.run` with clear `success:false` + `error`; capped timeout to 60000ms; truncates stdout/stderr in results to reduce bloat. No core changes.
- Documented policy/cap in `apps/terminal/manifest.py` (description/params, version bump 1.0.1).
- Observed: `python3 tests/sim_observe.py` (terminal echo smoke still works, full session complete). Direct sim dispatch observation (`open` -> `execute` allowed `echo allowed-ok` -> context, and rejected `rm -rf /` / `echo hi; whoami` with policy errors shown in results and context). No queue item taken (open P0 issue existed). No commit created.