# [P1] `sqlite_query` executes arbitrary SQL in read-write mode with no safety guard

- Status: open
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
(leave empty; builder fills in what it did + commit)
