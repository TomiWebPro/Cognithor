# [P1] Terminal allowlist has no filesystem/workspace confinement (arbitrary host path access)

- Status: done
- Area: security
- Found: 2026-11-17 by cognithor-audit (run #current)
- App/core paths:
  - `apps/terminal/handler.py:10,15-34,36-46,66-109`
  - `apps/terminal/manifest.py:4-11,15-25`
  - `sim_agent_service/simulator.py` (terminal executed via same app handler/dispatch contract)

## Problem
After 002 added a binary allowlist and timeout/output caps, the terminal app is still not jailed to a workspace or safe filesystem scope. Validation only restricts the executable name and rejects shell metacharacters/path-prefixed binaries; it does not constrain arguments, working directory, or accessible paths.

Concrete refs:
- `apps/terminal/handler.py:10` allows general file/inspection binaries: `ALLOWED_BINARIES = {"echo", "ls", "pwd", "cat", "date", "whoami", "uname", "python3"}`.
- `apps/terminal/handler.py:15-34` `_validate_command` rejects forbidden chars and `/` or `.` in the binary token only, but accepts arbitrary argument strings (including absolute or traversal-style paths) and does not enforce a cwd/jail.
- `apps/terminal/handler.py:66-85` `execute_command` runs `subprocess.run(command, shell=True, ..., timeout=timeout_seconds)` from the current process environment/directory with no path sandbox.
- `apps/terminal/manifest.py:4-11` describes a "safe-by-default policy" but documents no filesystem confinement.

As a result, allowlisted commands can read/list arbitrary readable host locations (e.g. `cat /etc/passwd`, `ls /home`, `cat <project-secret-path>`), which is broader than a jailed terminal.

## Why it matters (vision link)
`VISION.md` requires: "Safe by default: `terminal` jailed, network calls capped, timeouts enforced, confirmations honored, no secrets in code." A command allowlist without filesystem confinement leaves the terminal unjailed in practice and weakens the harness safety boundary for both agents and humans driving via the simulator.

## Suggested fix
App-local, one-session hardening (no core change expected):
1. Define and enforce a confinement policy in `apps/terminal/handler.py` (e.g. restrict allowed path arguments to a configured root such as the agent workspace/session cwd, reject absolute paths outside it, and/or run with a confined working directory). Keep the binary allowlist and metacharacter blocking.
2. Return clear `success: false` policy errors for out-of-scope paths/operations so failures remain observable in the simulator.
3. Update `apps/terminal/manifest.py` to document the actual confinement guarantees/limits (and any config knob if added). Coordinate with open 009/069 as needed (009: interpreter scope, 069: `shell=False`) but do not duplicate them; focus this fix on filesystem jail/path confinement.
4. Verify allowed in-scope and denied out-of-scope cases by driving the simulator path (`python main.py -s` or scripted dispatch through app execute).

## Builder notes
Fixed app-locally in `apps/terminal/handler.py` + `apps/terminal/manifest.py` (no core/`_lib`/dept-app-dir changes). Added `_confined_argv()`: the child now runs with `cwd` set to the first existing allowed root, and every non-flag argument to `cat`/`ls` is resolved through the shared `apps/_lib/path_guard.resolve_fs_path()` (relative args resolved against the confined workspace, absolute/`~`/traversal/symlink escapes denied with a clear `success: false` "Filesystem confinement" error). Roots come from trusted per-agent `_app_config` (`fs_allow_roots`/`allowed_roots`), defaulting to workspace cwd + temp dir. Denial reason and workspace are recorded in the terminal tab (`Workspace:` / `Policy:` lines) so it stays observable. Binary allowlist, shlex tokenization, metacharacter blocking, shell=False and timeout/output caps all preserved. Manifest documents the jail + config knobs (v1.1.0).

Verified via scripted simulator observation (this checkout has no root `main.py`; `python3 tests/sim_observe.py` is the agent.md-sanctioned equivalent of `python main.py -s`): exit 0, `manifest terminal: OK`, `terminal echo: exit=0 stdout='hello'`, `OBSERVE SESSION COMPLETE`. Focused dispatch observation: in-scope `echo hello`/`pwd`/`cat a.txt`/`cat sub/../a.txt` succeed inside `/tmp/.../work`; out-of-scope `cat /etc/passwd`, `ls /home`, `cat ../../etc/passwd` and a symlink-to-`/etc/passwd` all return `success=False`, `exit=-1` with path-guard denial text, and the denial renders in the opened terminal tab.

Commit: `fix: 070-terminal-allowlist-no-filesystem-jail-p1`
