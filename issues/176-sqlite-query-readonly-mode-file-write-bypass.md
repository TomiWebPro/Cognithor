# [P1] sqlite_query "read-only" mode silently writes files outside the FS jail via VACUUM INTO / ATTACH

- Status: open
- Area: security
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `apps/sqlite_query/handler.py:200-205` (read-only connect via `file:<path>?mode=ro`)
  - `apps/sqlite_query/handler.py:209` (`cur.execute(query, tuple(query_params))` with no statement allow-list)
  - `apps/sqlite_query/handler.py:242-256` (no-result refusal returned *after* the statement ran)
  - `apps/sqlite_query/handler.py:165-172` (jail check covers only `dbPath`)

## Problem
The read-only branch claims SQLite's `mode=ro` URI is authoritative:

```python
# :200-205
# Issue #057: read-only is the default. SQLite's mode=ro URI is
# authoritative — no SQL trick can turn this handle into a write
# connection, so DML/DDL fails inside SQLite itself.
conn = sqlite3.connect(Path(db_abs).as_uri() + "?mode=ro", timeout=5.0, uri=True)
...
cur.execute(query, tuple(query_params))          # :209 — arbitrary SQL runs first
```

That is false for statements whose side effect is a *different file*. `mode=ro` protects only the main DB; `VACUUM INTO '<path>'` writes a complete database to an arbitrary path, and `ATTACH DATABASE '<path>' AS w` creates an arbitrary file, neither of which goes through `resolve_fs_path`. Both are single statements with no result set, so `cur.description` is empty and the app returns the reassuring refusal text below *after the file has already been created*:

```python
# :246-256
return {"success": False,
        "error": "Read-only mode: statement produced no result set. ...",
        "query_mode": "read-only", ...}
```

Verified against current `main`: `execute_sqlite_query(src.db, "VACUUM INTO ?", query_params=[out], app_config={"fs_allow_roots":[dir]})` returned `success=False, query_mode="read-only"` yet created `out` (8192 bytes) containing the source rows. `ATTACH DATABASE ? AS w` likewise created an out-of-root DB file while reporting the same refusal. The tab interface still renders `Query mode: read-only`. The agent-visible result is a lie about what happened. This is not #057 (that issue fixed default read-write DML/DDL and is done); the builder note there asserts "no SQL trick can escalate the handle", which this finding disproves.

## Why it matters (vision link)
VISION.md:26-27 "Safe by default ... confirmations honored, no secrets in code" and VISION.md:31 "unjailed shell, unbounded fetch, missing timeouts, secrets". A tool advertised as read-only writes attacker-chosen files outside the workspace jail (config, shell profiles, credential stores) with no confirmation, and reports failure while succeeding. VISION.md:22-23 also requires a human stepping through the simulator to see what the agent did — here the interface hides the mutation.

## Suggested fix
App-shaped, no core or `_lib/` edits:
1. In the read-only branch only, harden the connection before executing caller SQL: `conn.execute("PRAGMA query_only=ON")` **and** `conn.set_authorizer(...)` denying `SQLITE_ATTACH` / `SQLITE_DETACH`. Verified on this checkout: with both in place, `VACUUM INTO` and `ATTACH` raise "authorization denied" and create no file, while `SELECT * FROM t` still works. `query_only` alone is insufficient — `ATTACH` still creates a file, so keep the authorizer.
2. Decide read-only statements **before** `cur.execute` (explicit allow-list such as `SELECT` / `WITH` / value-returning `PRAGMA`), so side-effecting statements never run and the `:246` refusal is truthful. Keep the existing `query_mode` / `elapsed_ms` / truncation result shapes unchanged.
3. Observe in `python -m cli_service.server -s`: a normal `SELECT` is unchanged; `VACUUM INTO ?` and `ATTACH DATABASE ?` return a policy error, create no file, and the tab still reports read-only honestly.

## Builder notes

