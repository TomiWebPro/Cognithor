# [P1] `sqlite_query` allows unrestricted database path access (no workspace jail)

- Status: done
- Area: security
- Found: 2026-11-16 by cognithor-audit (run #current)
- App/core paths:
  - `apps/sqlite_query/handler.py:21-107` (`execute_sqlite_query`)
  - `apps/sqlite_query/manifest.py`

## Problem
The `sqlite_query` app accepts any caller-supplied `dbPath`, resolves it with `os.path.abspath(os.path.expanduser(...))`, and opens it directly via `sqlite3.connect(...)` with no workspace-root confinement, allowlist, or canonical-path guard (beyond existence/not-directory checks). An agent or simulator user can therefore point the app at arbitrary readable SQLite databases on the host (and run arbitrary SQL statements against them), subject only to OS permissions.

Concrete behavior:
- `apps/sqlite_query/handler.py:45-55` computes `db_abs` from untrusted input and only checks `os.path.exists` / `os.path.isdir` before use.
- `apps/sqlite_query/handler.py:58-61` opens and executes the provided query (`cur.execute(query, tuple(query_params))`), returning rows/changes without any path sandbox.
- This is the same unrestricted-path class already tracked for filesystem apps in issue 013, but `sqlite_query` is a separate app with direct database read/write capability and is not covered by 013's listed scope.

## Why it matters (vision link)
VISION.md requires "Safe by default..." and explicitly calls out security risks (unjailed/unbounded access and related trust issues). Allowing unconstrained DB targeting contradicts safe-by-default operation and makes agent/simulator runs able to access or mutate data outside the intended project scope.

## Suggested fix
App-shaped, extension-only fix (one session):
1. Introduce a shared path guard in `apps/_lib/path_guard.py` (or equivalent, if not yet present) that resolves/canonicalizes paths and enforces allowed roots (default: workspace/repo root or an explicit safe base), rejecting traversal/symlink escapes outside policy with a clear error.
2. Apply the guard in `apps/sqlite_query/handler.py` before connecting; keep errors observable (include attempted path and reason).
3. Consider a conservative per-agent config option (e.g. allowed DB roots) consistent with other FS-app policy work, defaulting to workspace-only.
4. Reuse the same guard for the filesystem apps tracked in 013 when that work lands to avoid duplicated security logic (leverage).

## Builder notes
Fixed in commit `fix: sqlite-query-unrestricted-db-path-p1`. `execute_sqlite_query`
now resolves `dbPath` through the existing shared guard
`apps/_lib/path_guard.py::resolve_fs_path(must_exist=True, expect="file")`
before `sqlite3.connect` (no `_lib` edits). It accepts `app_config` from the
handler's `_app_config`, so a per-agent `fs_allow_roots` / `allowed_roots`
extends the default [workspace cwd, system temp] roots. Paths outside those
roots (including symlink escapes) are rejected with the standard
`path_error_result` error result ("Path access denied: ... resolves outside
allowed roots [...]"), carrying `dbPath`, `query` and a `past_action_summary`
so denials are observable in past actions / tab context. Missing files and
directories return the same structured errors as the other fs apps. The
`#095` progress-handler timeout budget and query truncation are unchanged.
Observed via the simulator (open → execute → read context): an in-root DB
SELECT returns rows; a DB under $HOME is denied with the allowed-root list;
granting `fs_allow_roots=$HOME` makes the same query succeed; missing file and
directory targets return structured errors. No P2 / waste / leverage files or
other issues touched; no new apps or issues created.
