# [P2] bcrypt user-management runs synchronously on the event loop with no rate limit

- Status: done
- Area: security
- Found: 2026-11-28 by cognithor-audit (run #issue-finder-2026-11-28)
- App/core paths:
  - `api_service/routers/settings_router.py:92-106` — `async def create_user(...)`; `:105` calls `config_mgr.create_user(...)` (bcrypt hash, no rate limit)
  - `api_service/routers/settings_router.py:109-126` — `async def change_password(...)`; `:120` `config_mgr.verify_user(...)` (bcrypt verify) and `:124` `hash_password(new_password)` — two bcrypt ops, no rate limit
  - `api_service/database.py:31-36` — `hash_password()` / `verify_password()` use default-cost `bcrypt.gensalt()` / `bcrypt.checkpw()` (~250 ms each)
  - `api_service/database.py:185-191`, `:196-203` — `create_user()` / `verify_user()` call the blocking bcrypt helpers
  - `api_service/routers/auth_router.py:14-28`, `:31-45` — the only route with a rate limit is `POST /token` (`_LOGIN_RATE_LIMIT = 5` / 60 s); the settings user routes have none

## Problem

The user-management routes are `async def` but perform CPU-bound bcrypt operations inline on the event-loop thread, and unlike `/token` they have **no rate limiting**:

```python
# api_service/routers/settings_router.py:92-105
@router.post("/settings/users")
async def create_user(payload: dict[str, str], config_mgr=Depends(get_config_mgr), _=Depends(get_current_user)):
    ...
    config_mgr.create_user(username, password)   # -> bcrypt.hashpw(..., bcrypt.gensalt())

# api_service/routers/settings_router.py:109-125
@router.put("/settings/users/me/password")
async def change_password(...):
    if not config_mgr.verify_user(current_user, old_password):  # -> bcrypt.checkpw
        ...
    config_mgr._svc.execute(
        "UPDATE api_users SET hashed_password = ? WHERE username = ?",
        (hash_password(new_password), current_user),             # -> bcrypt.hashpw
    )
```

`hash_password()` / `verify_password()` (`api_service/database.py:31-36`) use bcrypt's default cost (~250 ms each), and FastAPI does not move `async def` bodies off the event loop. A single JWT holder can fire many concurrent `POST /settings/users` or `PUT /settings/users/me/password` requests; each parks the loop in `bcrypt` for ~250 ms (two ops for a password change). A modest burst saturates the single uvicorn thread and stalls `/health`, `/token`, alarm dispatch and agent chat — the same API-wide freeze documented in #458, but from a different route family and with no rate-limit backstop at all. `change_password` also writes a row on every request, inflating `api_users`.

Distinct from open #458 (provider-test routes' blocking `httpx` calls), #304 (`/stats/*` SQLite aggregates), and #236 (bcrypt's 72-byte password limit causing phantom users/500s). None names the settings user routes, the ~250 ms default-cost hash as an event-loop CPU DoS, or the missing rate limit there.

## Why it matters (vision link)

`VISION.md:27` — "Safe by default ... timeouts enforced"; `VISION.md:31` names "missing timeouts" as a first-class security lens. An authenticated caller freezing the "universal LLM gateway" (`VISION.md:3`) breaks the guarantee that a human can always step into the agent's shoes (`VISION.md:22-23`). Frozen-core exception (`VISION.md:12-15`): these are API routes, not apps, so no app-shaped fix exists.

## Suggested fix

1. Wrap the blocking work in `settings_router.py:105,120,124` with `await run_in_threadpool(...)` (or redeclare both routes as plain `def` so FastAPI schedules them in a worker thread).
2. Apply the same per-IP/per-user rate limit used by `POST /token` (`auth_router.py:14-28`) to `create_user` and `change_password`, so a burst cannot monopolize the API.
3. Observe, don't assert (`agent.md:29-37`): fire a burst of `POST /settings/users` against a local instance while curling `/health` in a loop and READ the output — `/health` must remain responsive and the burst must be throttled. Run `tests/sim_observe.py` and read the full output.

## Builder notes
Batch-A (0659bbe/23da763, merged e412e46): fix + regression test (tests/test_batch_a_auth_hardening_fix.py or flipped baseline). Targeted 113 green.
