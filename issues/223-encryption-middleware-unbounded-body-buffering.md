# [P1] `EncryptionMiddleware` buffers unbounded request/response bodies; note content is a one-request OOM amplifier

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit
- App/core paths:
  - `api_service/middleware.py:35-38` (unbounded `await request.body()` for any Bearer request)
  - `api_service/middleware.py:61-81` (unbounded `resp_body += chunk` + base64 expand on encrypt)
  - `api_service/routers/notes_router.py:21-45` (`GET /agents/{id}/notes` returns full note content)
  - `api_service/routers/notes_router.py:49-64` (`POST /agents/{id}/notes` accepts content verbatim)
  - `core/notes/notes_handler.py:58-63` (inserts content with no truncation)

## Problem

Every authenticated request (any Bearer header) is fully buffered on both the
way in and the way out by the encryption middleware, with no size cap:

```python
# api_service/middleware.py:38
body = await request.body()                 # whole request body in memory

# api_service/middleware.py:61-69
if 200 <= response.status_code < 400 and jwt is not None:
    resp_body = b""
    async for chunk in response.body_iterator:
        resp_body += chunk                  # no cumulative cap
    if resp_body:
        enc = encrypt_payload(resp_body.decode(), key)   # + ~1.33x base64 copy
        return JSONResponse(content=enc, status_code=response.status_code)
```

The notes router makes this trivially reachable: `POST /agents/{id}/notes`
stores `content` verbatim with no length check (`notes_router.py:60-64`), and
`GET /agents/{id}/notes` returns each note's **full** `content`
(`notes_router.py:31-45`) — unlike `/agents/runtime`, which slices to 200 chars
elsewhere. One authenticated POST of a multi-hundred-MB string is persisted
intact; the following GET materializes the full body in the router, buffers it
a second time in `resp_body`, then `encrypt_payload` plus base64 adds a third
~1.33x copy. A single request can drive several multiples of the payload into
process memory and OOM the API gateway every agent depends on. No
`Content-Length` check, streaming cap or early-413 exists on this path.

Distinct from #199 (per-turn *context* bloat), #214 (missing owner check) and
#220 (login-map growth): this is an uncapped HTTP body on the encryption
boundary, in frozen `api_service/` — the same exception class as #108, #153 and
#194, where a core change is unavoidable.

## Why it matters (vision link)

VISION.md:26-27 "Safe by default: ... network calls capped"; VISION.md:31
security lens; VISION.md:22-23 — the CLI/simulator depends on this API, so an
availability failure here breaks the human rehearsal loop.

## Suggested fix

Frozen-core change (note why in Builder notes), one session:

1. In `EncryptionMiddleware.dispatch`, reject oversized inbound bodies before
   `call_next` with `413` using a fixed budget (e.g. 1 MB) on `len(body)`; exempt
   only the already-excluded public paths from `_is_excluded`.
2. Replace the unbounded `resp_body += chunk` loop with a cumulative byte cap.
   On overflow, either stream the original `response.body_iterator` through
   unchanged (sacrificing encryption for that oversized response, with a log)
   or return a small structured error; do not continue buffering.
3. Independently cap `content` at `POST /agents/{id}/notes` and
   `PUT /notes/{id}` so the amplifier cannot be planted in the first place.
4. Observe with the FastAPI TestClient: a > 1 MB note POST is rejected, a normal
   note round-trips through the encrypted response unchanged, and a large
   response no longer gets fully re-buffered.

## Builder notes
Batch-C (2519dec, merged dd478df): network fix + regression test in tests/test_batch_c_network_regressions.py or flipped baseline. Targeted 75 + app-smoke green.

