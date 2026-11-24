# [P1] sqlite_query write mode writes arbitrary files outside the FS jail via ATTACH / VACUUM INTO

- Status: done
- Area: security
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `apps/sqlite_query/handler.py:196-198` (write branch opens `sqlite3.connect(db_abs, timeout=5.0)` with no authorizer / `query_only`)
  - `apps/sqlite_query/handler.py:208-209` (`cur.execute(query, tuple(query_params))` — arbitrary SQL, no statement allow-list)
  - `apps/sqlite_query/handler.py:165-172` (the FS jail check covers only `dbPath`; no other file path from the statement is checked)
  - `apps/sqlite_query/handler.py:70-86` (`_write_mode` takes `allow_write`/`confirm_write` from model params before per-agent config)
  - `apps/sqlite_query/handler.py:242-265` (no-result statements are committed and reported as a successful write)
  - `apps/sqlite_query/manifest.py:3-10` ("Database paths are confined to allowed roots")
  - `issues/176-sqlite-query-readonly-mode-file-write-bypass.md` — open, but its fix is explicitly scoped to the **read-only** branch only

## Problem

#176 establishes that `VACUUM INTO ?` and `ATTACH DATABASE ?` create files whose
paths are never passed through `resolve_fs_path`, and hardens only the
read-only branch. The **write** branch has the same hole and no compensating
control: with `allow_write=true, confirm_write=true` (both ordinary model
params per `_write_mode`) the connection is a plain read-write handle and any
SQL runs.

```python
# apps/sqlite_query/handler.py:196-209
if mode == "write":
    conn = sqlite3.connect(db_abs, timeout=5.0)      # no authorizer, no query_only
...
cur.execute(query, tuple(query_params))             # VACUUM INTO / ATTACH are valid SQL
...
conn.commit()                                        # :257 — reported as success
```

Verified on current `main` with an allowed root `A` and a scratch DB inside it:

```
execute_sqlite_query(src.db, "VACUUM INTO ?", [outside_root/'leak.db'],
                     app_config={'fs_allow_roots':[A]},
                     allow_write=True, confirm_write=True)
  -> {'success': True, 'query_mode': 'write', 'elapsed_ms': 0}
  -> created /tmp/.../leak.db (8192 bytes) OUTSIDE every allowed root
```

`ATTACH DATABASE ? AS w` behaves the same way. The app therefore creates
attacker-chosen files anywhere the service user can write (startup dirs, dotfiles,
credential stores) while the tab interface reports an ordinary successful
`query mode: write` — a human stepping through the simulator cannot see the
out-of-root side effect. This is not #176 (read-only branch and its truthful
refusal), not #057 (which added the allow_write/confirm_write gate and never
addressed file side effects), and not #182 (the service DB is *inside* the jail).

## Why it matters (vision link)

VISION.md:26-27 "Safe by default ... confirmations honored"; VISION.md:31
security lens ("unjailed shell ... secrets"); VISION.md:22-23 requires the
human in the simulator to see what the agent did. A tool advertised as jailed
to "allowed roots" escapes that jail with a single SQL statement, and the
confirmation checkbox is satisfied by the same untrusted caller.

## Suggested fix

App-shaped, one session, fs dept owns `apps/sqlite_query/` (no core/`_lib/`
changes):

1. Harden the connection for **both** modes before executing caller SQL:
   `conn.set_authorizer(...)` denying `SQLITE_ATTACH` / `SQLITE_DETACH`
   (and consider `SQLITE_LOAD_EXTENSION`), plus `PRAGMA query_only=ON` in the
   read-only branch. Verified on this checkout: an authorizer denial raises
   before any file is created, while `SELECT` and in-DB writes still work.
2. Decide the statement class before `cur.execute` in read-only mode (explicit
   `SELECT`/`WITH`/value-returning `PRAGMA` allow-list) so #176's refusal is
   truthful; in write mode, reject the file-creating statements rather than
   silently permitting them. Keep `dbPath` confinement unchanged.
3. Surface the denial as a structured `{"success": False, "error": ...}` result
   with the existing `query_mode`/`elapsed_ms`/truncation fields intact.
4. Observe in `python -m cli_service.server -s`: a normal `SELECT` and an
   in-DB `INSERT` (with confirmations) are unchanged; `VACUUM INTO ?` and
   `ATTACH DATABASE ?` create no file and return an observable policy error in
   both read-only and write modes.

## Builder notes
Fixed in `apps/sqlite_query/handler.py`: added an up-front statement policy
(`_statement_policy_error` + `_leading_verb`, comment-aware) that refuses
ATTACH / DETACH / VACUUM in **both** read-only and write modes before SQLite
runs them, plus a read-only verb allow-list (SELECT/WITH/VALUES/PRAGMA/EXPLAIN,
no PRAGMA assignments) so the no-result refusal is truthful. Defense in depth:
every connection now installs `set_authorizer(_deny_file_side_effects)`
(denies SQLITE_ATTACH / SQLITE_DETACH / SQLITE_LOAD_EXTENSION), and read-only
connections also set `PRAGMA query_only=ON`. Authorizer denials are surfaced
as an observable SQL-policy error.

Observed: normal SELECT (2 rows) and in-DB INSERT (1 change) still work;
`VACUUM INTO ?` and `ATTACH DATABASE ?` (including a `/* comment */`-prefixed
variant) return `success=False` with `query_mode`/`elapsed_ms` intact and create
**no** files outside the allowed root, in both modes. `python3 tests/sim_observe.py`
exit 0; `pytest tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q`
21 passed (no new failures). No core/ or `_lib/` edits.
Commit: `fix: #186 block sqlite_query ATTACH/VACUUM file escapes in both modes`.
