# [P1] Provider "test" routes are async but run blocking HTTP — any JWT holder can freeze the whole API

- Status: done
- Area: security
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `api_service/routers/providers_router.py:137-143` — `async def test_provider(...)`; `:151` calls `endpoint_mgr.test_model(name, model_name)`, `:159` calls `endpoint_mgr.check_status(name)`
  - `api_service/routers/providers_router.py:177-183` — `async def test_model(...)`; `:188` calls `endpoint_mgr.test_model(name, model)`
  - `endpoint/manager.py:167-193` — `check_status()` calls `instance.chat(...)` synchronously at `:172`
  - `endpoint/manager.py:195-225` — `test_model()` calls `instance.chat(...)` synchronously at `:205`
  - `endpoint/providers.py:113` (`def chat`), `:159` (`with client.stream("POST", ...)`), `:207-211` (`_build_client()` returns a synchronous `httpx.Client`), `:16` (`MAX_TIMEOUT_SECONDS = 120`), `:301` (`for raw_line in resp.iter_lines()`)

## Problem

Both provider-test endpoints are declared `async def` but call the synchronous gateway directly on the event-loop thread:

```python
# api_service/routers/providers_router.py:137-159
@router.post("/providers/{name}/test")
async def test_provider(..., _: str = Depends(get_current_user)):
    ...
    result = endpoint_mgr.test_model(name, model_name)   # blocking network I/O
    ...
    status_result = endpoint_mgr.check_status(name)      # blocking network I/O
```

`EndpointManager.test_model`/`check_status` (`:205`, `:172`) invoke `HttpProvider.chat()`, whose `with client.stream(...)` at `endpoint/providers.py:159` is a synchronous `httpx.Client` call (`_build_client`, `:207-211`). FastAPI does **not** move `async def` route bodies to a worker thread, so the single uvicorn event loop parks inside httpx for the entire request — up to 120 s of idle timeout (`providers.py:16`), indefinitely against a trickling SSE response (`iter_lines()` at `:301`, the same idle-timeout blind spot described in open #227).

Concrete exploit: any JWT holder registers a provider whose `base_url` is a slow/trickling socket (allowed by the still-open absolute-path SSRF issue #183), then fires several concurrent `POST /providers/{name}/test` requests. Every coroutine in the process — `/health`, `/token`, alarm dispatch, agent chat — stops being serviced until those sockets close. There is no body-size guard, concurrency limit, or wall-clock deadline on this path; repeated calls keep the API dark for as long as the attacker holds the connections.

This is distinct from #227 (which is about the agent-turn LLM call starving the simulator/agent, not the REST surface), #286 (which is about test routes *persisting* routing state), and #307 (which is about credential-bearing exception strings). None names the event-loop blocking or its fix.

## Why it matters (vision link)

`VISION.md:26-27` — "network calls capped, **timeouts enforced**"; `VISION.md:31` names "missing timeouts" as a first-class security lens; `agent.md:22-23` makes the single universal `HttpProvider` gateway the trust boundary. A one-request, authenticated API-wide denial of service defeats the "human can always step into the agent's shoes" guarantee (`VISION.md:22-23`): while the loop is parked there is no turn to observe at all. Frozen-core exception: apps never construct API routes or the HTTP client, so there is no app-shaped fix.

## Suggested fix

1. Offload the blocking calls in `api_service/routers/providers_router.py:151,159,188` with `await run_in_threadpool(...)` (starlette.concurrency), or redeclare both routes as plain `def` so FastAPI dispatches them to the threadpool. Keep the response shapes unchanged.
2. Complement open #227's total-wall-clock deadline in `HttpProvider.chat()` so a trickling endpoint cannot hold a worker thread forever either; #286's non-persisting test semantics are a separate fix.
3. Observe with a local stub provider that accepts the connection and dribbles one byte every few seconds: while a test request is in flight, `/health` and `/token` must still respond promptly; with a deadline configured, the test result must report the timeout rather than hang.

## Builder notes
Batch-A (0659bbe/23da763, merged e412e46): fix + regression test (tests/test_batch_a_auth_hardening_fix.py or flipped baseline). Targeted 113 green.
