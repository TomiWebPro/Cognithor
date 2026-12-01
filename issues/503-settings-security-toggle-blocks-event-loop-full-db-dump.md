# [P1] `PUT /settings/security` performs two full synchronous DB dumps on the async event loop

- Status: done
- Area: security
- Found: 2026-11-28 by cognithor-audit (run #issue-finder-2026-11-28)
- App/core paths:
  - `api_service/routers/security_router.py:35-41` — `async def update_security_settings(...)` (FastAPI does not offload `async def` bodies to a worker thread)
  - `api_service/routers/security_router.py:62` — `config_mgr.toggle_encryption(enable)` (synchronous)
  - `api_service/routers/security_router.py:65` — `endpoint_mgr.log.db.toggle_encryption(enable)` (second synchronous full rewrite, of the log DB)
  - `api_service/routers/security_router.py:56-59`, `:70-71` — `encryption_in_progress` only rejects *overlapping* toggles; no rate limit, no cap on sequential calls
  - `api_service/database.py:167-172` — `ApiConfigManager.toggle_encryption()` delegates straight to `SecureDbService.toggle_encryption()`
  - `secure_db_service/service.py:344` — `toggle_encryption()` holds `self._lock` across the entire rewrite
  - `secure_db_service/service.py:327-328` — `script = "".join(src_conn.iterdump())` then `dst_conn.executescript(script)` — materializes the **whole database** as one in-memory string and replays it, with no statement deadline

## Problem

The encryption-toggle route is declared `async def` but runs two heavyweight, fully synchronous database rewrites directly on the uvicorn event loop:

```python
# api_service/routers/security_router.py:55-71
if "database_encryption_enabled" in payload:
    if request.app.state.encryption_in_progress:
        raise HTTPException(status_code=409, detail="Encryption change already in progress")
    request.app.state.encryption_in_progress = True
    try:
        enable = payload["database_encryption_enabled"].lower() in ("true", "1", "yes")
        config_mgr.toggle_encryption(enable)          # full DB dump/rewrite (main DB)
        endpoint_mgr.log.db.toggle_encryption(enable) # full DB dump/rewrite (log DB)
        ...
    finally:
        request.app.state.encryption_in_progress = False
```

`SecureDbService.toggle_encryption()` (`secure_db_service/service.py:339-416`) takes `self._lock` for the whole operation and, in `_transfer()` (`:327-328`), builds the entire database as a single Python string via `"".join(src_conn.iterdump())` and then replays it with `executescript()`. Both the memory used and the wall-clock time scale with total DB size; the log DB is unbounded (open #325). The route does this **twice** per request (main DB at `:62`, log DB at `:65`).

The `encryption_in_progress` flag (`:56`, `:59`, `:71`) only rejects *concurrent* toggles — but because each request monopolizes the single event loop, overlapping requests cannot even interleave; an authenticated caller can simply issue toggles back-to-back:

```
PUT /settings/security {"database_encryption_enabled":"false"}
PUT /settings/security {"database_encryption_enabled":"true"}
... repeat
```

Every other coroutine in the process — `/health`, `/token`, alarm dispatch, agent chat — is starved for the full duration of every dump/replay, and repeated sequential calls keep the API dark indefinitely. This is a memory-amplifying, authenticated, API-wide DoS with no timeout and no rate limit, on the flagship security control of the harness.

Distinct from open #458 (which names only the provider-test routes' blocking `httpx` calls), #304 (unbounded `periods` full-table aggregates in `/stats/*`), and #322/#459/#495 (encryption *authorization/flag semantics*). None of those names `PUT /settings/security`, `SecureDbService.toggle_encryption()`, or `iterdump()`'s whole-DB in-memory amplification.

## Why it matters (vision link)

`VISION.md:27` — "Safe by default: ... timeouts enforced"; `VISION.md:31` names "missing timeouts" as a first-class security lens. `VISION.md:3` calls the API a "universal LLM gateway": a one-request authenticated freeze of that gateway denies service to every agent, defeating the "human can always step into the agent's shoes" guarantee (`VISION.md:22-23`). Frozen-core exception (`VISION.md:12-15`): API routes and the DB service are infrastructure, not apps, so there is no app-shaped fix.

## Suggested fix

1. Offload both toggle calls in `api_service/routers/security_router.py:62,65` with `await run_in_threadpool(...)` (`starlette.concurrency`), or redeclare the route as a plain `def` so FastAPI dispatches it to a worker thread. Keep the response shape unchanged.
2. Add a rate limit / minimum interval for encryption toggles (the `encryption_in_progress` flag alone does not bound sequential calls), so an authenticated caller cannot loop the rewrite.
3. Replace `"".join(src_conn.iterdump())` + `executescript()` in `secure_db_service/service.py:327-328` with a bounded/streamed transfer, and add a statement deadline, so a large DB cannot balloon memory or hang a worker thread forever.
4. Observe, don't assert (`agent.md:29-37`): with a large log DB, fire two toggles while curling `/health` in a tight loop and READ the output — `/health` must stay responsive and each toggle must complete in bounded time. Run `tests/sim_observe.py` and read the full output.

## Builder notes
Batch-A (0659bbe/23da763, merged e412e46): fix + regression test (tests/test_batch_a_auth_hardening_fix.py or flipped baseline). Targeted 113 green.
