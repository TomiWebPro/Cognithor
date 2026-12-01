# [P1] Unbounded `periods` query param triggers N full-table SQLite aggregates on the API event loop

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `api_service/routers/stats_router.py:25-26`, `:37-38`, `:50-52`, `:67-68` — raw `periods: str` is `split(",")` with no length cap, count cap, dedupe or allowlist; the routes are `async def`.
  - `endpoint/database.py:608-617` — `get_token_usage_by_period` loops over every supplied period.
  - `endpoint/database.py:709-718` — `get_timing_by_period` loops over every supplied period.
  - `endpoint/database.py:743-768` — `get_timing_by_agent_periods`: N periods × M agents aggregate queries per request.
  - `endpoint/database.py:591-606` — unknown strings (and `"all"`) map to `None` → no `WHERE` clause → full scan.
  - `endpoint/database.py:552-556` — the underlying `SELECT SUM(...) FROM usage_log` runs synchronously through `SecureDbService.query` (no timeout/deadline).
  - Contrast: open #220 covers unbounded *memory* in the unauthenticated login map; this is unbounded *synchronous DB work* in an authenticated route. No issue covers `/stats/*` or `_period_to_hours`.

## Problem

`periods` is an arbitrary query string with no bound:

```python
# api_service/routers/stats_router.py:25-26
period_list = [p.strip() for p in periods.split(",") if p.strip()] if periods else DEFAULT_PERIODS
data = endpoint_mgr.tracker.get_token_usage_by_period(period_list, agent_id=agent_id)
```

Each element becomes one synchronous SQLite aggregate:

```python
# endpoint/database.py:608-617
for p in periods:
    h = self._period_to_hours(p)
    result[p] = self.get_token_usage(period_hours=h, agent_id=agent_id)
```

`_period_to_hours` returns `None` for any unrecognised token (`:591-606`), and `get_token_usage` then builds `... FROM usage_log` with **no `WHERE`** (`:543-556`) — a full-table scan. A single authenticated request such as:

```
GET /stats/tokens/by-agent?periods=all,all,all,...   # a few thousand entries
```

therefore executes thousands of full `usage_log` aggregates (and, for `/stats/timing/by-agent`, thousands × number of agents). The routes are `async def` but call blocking `sqlite3` directly, so this work runs on the uvicorn event loop and stalls *every* other request — login, agent chat, alarm delivery. The response also grows one key per period, so a long list inflates the body. There is no cap on the query-string length, no dedupe of repeated periods, and no DB statement deadline.

## Why it matters (vision link)

VISION.md:24-25 — "Lean and fast ... every wasted token ... Bloat is the enemy"; the same principle applies to the shared gateway's request path. VISION.md:27 — "Safe by default ... network calls capped, timeouts enforced" — these routes have neither a cap nor a timeout. VISION.md:3 calls the API a "universal LLM gateway": a single authenticated caller can monopolise that gateway and deny service to all agents, which is the opposite of a safe, lean harness.

## Suggested fix

API/endpoint change is unavoidable — this is gateway infrastructure, not app logic, so it cannot be moved into an app. One session:

1. In all four `stats_router.py` handlers, cap `periods` by character length (e.g. 256) and by element count (e.g. 10), and dedupe while preserving order; return HTTP 422 on overflow.
2. Validate each period against an allowlist (`1h`, `3h`, `12h`, `24h`, `7d`, `all`) and reject unknown tokens with 422 instead of letting `_period_to_hours` silently turn them into full scans.
3. Run the synchronous tracker calls off the event loop (`fastapi.concurrency.run_in_threadpool`) or make the routes `def` so FastAPI schedules them in a worker thread; add a `busy_timeout`/statement deadline in `secure_db_service` if one is not already set.
4. Observe, don't assert: drive the API in the simulator environment with a long `periods` value and READ the response — it must be a bounded 422 or a small, bounded result, and other endpoints must remain responsive. Run `tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M1 (a4ce2c7, merged 5924e64): fix + regression/baseline test; targeted suites + sim_observe green.

