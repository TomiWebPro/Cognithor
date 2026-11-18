# [P0] `sqlite_query` has no query-execution timeout — a single query can hang the turn indefinitely

- Status: done
- Area: security
- Found: 2026-11-17 by cognithor-audit (run #095)
- App/core paths:
  - `apps/sqlite_query/handler.py:56` (`conn = sqlite3.connect(db_abs, timeout=5.0)`)
  - `apps/sqlite_query/handler.py:59` (`cur.execute(query, tuple(query_params))`)
  - `apps/sqlite_query/handler.py:69` (`cur.fetchmany(max_rows + 1)`)
  - `apps/sqlite_query/handler.py:101-104` (generic exception catch — no timeout handling)

## Problem

`execute_sqlite_query` passes `timeout=5.0` to `sqlite3.connect`, but that value is the **SQLite busy/lock-acquisition** timeout (how long to wait for a write lock held by another connection). It is **not** a statement execution timeout. There is no progress handler, no wall-clock deadline, and no worker-thread cancellation around `cur.execute` or `cur.fetchmany`:

```python
conn = sqlite3.connect(db_abs, timeout=5.0)
conn.row_factory = sqlite3.Row
cur = conn.cursor()
cur.execute(query, tuple(query_params))   # unbounded runtime
...
rows_raw = cur.fetchmany(max_rows + 1)    # unbounded runtime on pathological plans
```

Two consequences, both reachable from a normal `execute` command:

- A query such as `WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c) SELECT count(*) FROM c` or a large cross join never returns; `execute()` blocks the entire agent turn (and the simulator CLI) forever.
- A memory-heavy expression like `SELECT randomblob(1000000000)` allocates unbounded RAM before any of the `_CELL_MAX`/`_TOTAL_TEXT_MAX` truncation applies (truncation happens only after rows are materialized, `handler.py:73-83`), so the process can be OOM-killed.

The existing caps (`max_rows`, `_CELL_MAX`, `_TOTAL_TEXT_MAX`) bound *output size*, not *work done*. There is no `success: false` structured error for a timeout because no timeout exists.

## Why it matters (vision link)

`VISION.md`: "Safe by default: `terminal` jailed, network calls capped, **timeouts enforced**, confirmations honored." `terminal`, `fetch_url`, `web_search`, and `HttpProvider` all have enforced timeouts; `sqlite_query` is the one network/local resource app that does not. Because the context is rebuilt every turn, a hung app execute stalls the whole agent/simulator loop and makes the harness unobservable at exactly the moment a human tries to step in. This is distinct from #057 (read-write SQL / destructive writes) and #031 (DB path not jailed): a read-only, correctly-pathed query is still unbounded in time.

## Suggested fix

One session, app-local only (`apps/sqlite_query/handler.py`, no core changes):

1. Install a cancellation deadline on the connection before `execute`: `conn.set_progress_handler(callback, N)` where `callback` checks `time.perf_counter() - start` against a default budget (e.g. 2.0s, configurable via `timeout_seconds` param clamped to e.g. 1–15s) and returns non-zero to abort. SQLite then raises `sqlite3.OperationalError: interrupted`, which the existing catch converts into a structured `{"success": False, "error": "query timed out after Nms", "dbPath":..., "query":...}`. Install the handler before both `execute` and `fetchmany`.
2. Also bound the query text itself (reject `query` longer than e.g. 8000 chars) so enormous statements are refused before opening the DB.
3. Keep all current row/cell truncation, `max_rows` clamping, and read/write behavior unchanged; ensure the timeout error flows through `get_action_summary` so it is visible in past actions and the tab interface.
4. (Inventive, nobody asked for) Add an `elapsed_ms` field to the result and a one-line `Query time: N ms` in `generate_sqlite_query_interface` — this makes per-turn cost observable (vision: waste/observability) and gives humans an early warning before a query approaches the cap, at near-zero token cost.
5. Observe via `python main.py -s`: open a `sqlite_query` tab, run the recursive CTE above against a temp DB, and confirm it returns a timeout error and refreshes the tab instead of hanging; confirm a normal `SELECT` still returns rows with an `elapsed_ms` line.

## Builder notes
Fixed in commit `fix: #095 ...` (apps/sqlite_query/handler.py only).
`conn.set_progress_handler(deadline, 1000)` installed right after connect, so
both `execute` and `fetchmany` abort; budget from `timeout_seconds` param
clamped to 1-15s (default 2s); abort surfaces as structured
`query timed out after Nms` (flag-based, plus "interrupted" fallback) flowing
through `get_action_summary`; query text >8000 chars refused pre-open;
`elapsed_ms` added to every result and a `Query time: N ms` interface line.
Observed via simulator (open/execute/context): normal SELECT 5 rows in 0.03s
with elapsed_ms; recursive CTE aborts at exactly 2.03s wall with the timeout
error and tab refresh; 9009-char query refused; INSERT still works.
Known residual (same as suggested fix): single C-call allocations such as
`randomblob(1e9)` complete in finite time (~4s) instead of tripping the
deadline, because the progress callback only fires between VM opcodes — the
unbounded-hang class (recursive CTE / cross joins) is what this fix closes.
