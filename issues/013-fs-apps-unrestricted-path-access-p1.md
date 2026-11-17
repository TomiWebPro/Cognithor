# [P1] Filesystem apps allow unrestricted path access (no sandbox/allowlist)

- Status: done
- Area: security
- Found: 2026-11-16 by cognithor-audit (run #manual)
- App/core paths:
  - `apps/read_from_file/handler.py:9-40`
  - `apps/write_to_file/handler.py:9-28`
  - `apps/edit_file/handler.py:9-111`
  - `apps/list_directory/handler.py:20-70`
  - `apps/file_search/handler.py:34-113`

## Problem
`read_from_file`, `write_to_file`, `edit_file`, `list_directory`, and `file_search` accept arbitrary `filePath`/`path`/`query+path` inputs and operate directly on the host filesystem with the process user’s permissions. There is no workspace root/jail, allowlist, or canonical-path guard; an agent (or simulator user) can read/write/list/search outside intended project directories (e.g. `~/.ssh`, `/etc`, other repos), subject only to OS perms.

Concrete refs:
- `apps/read_from_file/handler.py:9-40` (`execute_read_file`) opens any resolved path via `open(file_path, ...)` with no base-dir constraint.
- `apps/write_to_file/handler.py:9-28` (`execute_write_file`) writes any `abs_path = os.path.abspath(file_path)` and may create parent dirs (`os.makedirs(dir_path, exist_ok=True)`).
- `apps/edit_file/handler.py:9-111` reads+writes any `os.path.abspath(file_path)` after existence/permission checks.
- `apps/list_directory/handler.py:20-70` lists any directory passed as `path` (no sandbox).
- `apps/file_search/handler.py:34-113` walks from `root = os.path.abspath(os.path.expanduser(path or "."))` with no restriction to a safe base.

## Why it matters (vision link)
VISION.md: “Safe by default: `terminal` jailed, network calls capped, timeouts enforced, confirmations honored, no secrets in code.” The harness treats terminal as jailed; filesystem tools are equally dangerous if unbounded. Leaving FS apps fully open increases blast radius (data exfiltration/read of secrets on disk, unintended writes) and contradicts “safe by default,” reducing trust in human-simulated/agent runs.

## Suggested fix
One-session, app-shaped steps (prefer extension-only, no core redesign):
1. Define a clear policy: default base dir = workspace root (e.g. repo/workdir) or require explicit opt-in. Implement a shared guard in a new `apps/_lib/path_guard.py` (create `apps/_lib/__init__.py` if needed) that resolves paths and rejects traversal outside allowed roots (with clear error messages).
2. Apply the guard in all five FS apps before any I/O; keep behavior deterministic and observable (error includes attempted path). Consider allowing absolute paths only when they resolve under allowed roots.
3. Add conservative defaults (deny symlink escapes if feasible) and document limits in manifests/descriptions where helpful.
4. (Inventive) Add a per-agent “fs allowlist roots” config knob (via existing agent app config patterns) so advanced users can expand roots safely instead of disabling apps; default remains workspace-only.

## Builder notes
- Added `apps/_lib/path_guard.py` with shared `resolve_fs_path`/allowed-roots resolution: expands `~`, uses `realpath` checks to reject symlink escapes, and denies paths resolving outside allowed roots with explicit errors. Default allowed roots are workspace (`cwd`) + system temp dir (keeps simulator/scratch flows working). Supports per-agent app config knob `fs_allow_roots`/`allowed_roots` (comma/newline string or list) to safely expand roots.
- Applied guard before any I/O in all five FS apps: `read_from_file`, `write_to_file`, `edit_file`, `list_directory`, `file_search` (read/list/search/edit require existing target types; write allows missing leaf within allowed ancestors and creates dirs inside allowed roots).
- Observed: `python3 tests/sim_observe.py` completed successfully (list/read/write/edit/file_watch flows under temp workspace). Extra sim dispatch showed `read_from_file` allowed for temp/workspace file and denied `/etc/hosts` with `Path access denied... resolves outside allowed roots [...]`; context reflected the tab/result. No commit created.