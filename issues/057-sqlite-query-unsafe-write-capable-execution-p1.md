# [P1] `sqlite_query` executes arbitrary SQL in read-write mode with no safety guard

- Status: done
- Area: security
- Found: 2026-11-16 by cognithor-audit (run #current)
- App/core paths:
  - `apps/sqlite_query/handler.py:57-101` (`execute_sqlite_query` connects, executes, commits)
  - `apps/sqlite_query/handler.py:63` (`cur.execute(query, tuple(query_params))`)
  - `apps/sqlite_query/handler.py:87-95` (non-result statements commit and return changes/last_row_id)
  - `apps/sqlite_query/manifest.py`

## Problem
`sqlite_query` opens the target database with `sqlite3.connect(db_abs, timeout=5.0)` in the default read-write/create-per-open behavior and executes caller-provided SQL verbatim. For statements without a result set it calls `conn.commit()` and reports `changes`/`last_row_id` (`handler.py:87-95`), so agents/simulator users can perform DML/DDL and other mutating operations against any DB file they can open (e.g. `INSERT/UPDATE/DELETE`, `DROP`, schema changes). There is no read-only mode, no statement restriction, and no confirmation/safety policy.

Concrete snippet:
```python
conn = sqlite3.connect(db_abs, timeout=5.0)
...
cur.execute(query, tuple(query_params))
...
if cur.description:
    ...
else:
    conn.commit()
    result.update({..., "changes": ..., "last_row_id": cur.lastrowid})
```

This is distinct from path-scope confinement (tracked separately in issue 031): even with an allowed/expected DB path, the app currently permits destructive or unintended writes by default.

## Why it matters (vision link)
`VISION.md` requires "Safe by default..." and that confirmations/safety be honored for risky actions. A query tool that can silently mutate databases by default violates safe-by-default operation and makes agent behavior harder to trust and observe; accidental or prompt-injected writes can corrupt state the agent (or human in simulator) depends on.

## Suggested fix
App-shaped fix (no core changes):
1. Default to a read-only connection mode for queries (e.g. SQLite URI `file:<path>?mode=ro` with `uri=True`, or enforce read-only via connection/open flags) and reject/disable commit paths in that mode; if write capability is needed, gate it behind an explicit parameter/config such as `allow_write` (default false) with clear confirmation semantics in the interface text.
2. For read-only mode, block or avoid executing statements that can have side effects beyond reading as appropriate (keep behavior explicit and observable in error/result messages).
3. Preserve existing truncation/bounding for returned rows/cells and keep the execute/result contract simulator-observable (`python main.py -s`): show whether the session/query is read-only vs write-enabled.
4. (Inventive) Add a compact "query mode: read-only|write" line in the tab interface and past-action summary so humans can immediately audit risk level on every turn.

## Builder notes
Fixed in commit `fix: sqlite-query-unsafe-write-capable-execution-p1` (one commit; code + this flip). Safe-by-default, app-shaped, no core/`_lib` edits and no new apps/issues:

- `execute_sqlite_query` now opens a **read-only** connection by default via SQLite's authoritative URI `file:<path>?mode=ro` (`uri=True`); no SQL trick can escalate the handle to read-write. The plain read-write connect and the only `conn.commit()` path are reachable solely in explicit write mode. A no-result statement in read-only mode returns an observable refusal instead of a changes/last_row_id summary; SQLite's own "attempt to write a readonly database" is wrapped in a clear read-only error.
- Writes require BOTH `allow_write=true` (per-call param **or** per-agent config) AND a per-call `confirm_write=true`. `allow_write` alone fails closed with "no statement was executed" before the DB is even touched. (Fixed a fallback bug where a present-but-`None` param masked the config value, so the documented per-agent `allow_write` config now works.)
- Observability: `query_mode` on every result/error, a `Query mode: read-only|write` line in the tab interface, and a `[read-only]`/`[write]` prefix on past-action summaries, so risk level is auditable each turn. Manifest documents both params + the config flag and the `query_mode` output (version 1.1.0 -> 1.2.0). Issue #031 path jail and #095 execution deadline are untouched.
- Verified via the simulator path a human drives (`python main.py -s` == `python -m cli_service.server -s`, and scripted `_dispatch` on temp DBs), open -> execute -> read context. Observed: default SELECT returns rows with `query_mode=read-only`; default INSERT and default DROP are blocked ("Read-only mode blocked this statement ... attempt to write a readonly database"); `allow_write` alone -> "Write mode requires allow_write=true AND confirm_write=true; no statement was executed"; `allow_write+confirm_write` -> success, `changes=1`, tab shows `Query mode: write`; per-agent config `allow_write` + `confirm_write` -> success; final DB contained only the two explicitly confirmed rows. Full smoke `python3 tests/sim_observe.py` completed clean (exit 0). No P2 / waste / leverage / dedupe-helper files, no other issue files or dept-owned app dirs, touched.
