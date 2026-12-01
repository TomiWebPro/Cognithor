# [P1] EncryptionMiddleware returns every 4xx/5xx response in plaintext on an otherwise valid Bearer request

- Status: done
- Area: security
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - `api_service/middleware.py:61` — `if 200 <= response.status_code < 400 and jwt is not None:` gates response encryption by status code
  - `api_service/middleware.py:83` — when that gate is false, `return response` hands back the original, unencrypted body
  - `api_service/middleware.py:35-43` — request decryption, by contrast, runs for any Bearer JWT regardless of the eventual response status
  - `api_service/middleware.py:70-76` — a second silent downgrade: any exception in `encrypt_payload` also returns the raw body
  - `api_service/main.py:134` — `app.add_middleware(EncryptionMiddleware)` installs it on every non-excluded route
  - `api_service/routers/providers_router.py:154-155` — `raise HTTPException(status_code=400, detail=str(e))` (4xx body from provider error text)
  - `VISION.md:8,26-31` — "security is JWT + AES-256-GCM"; security/secrets are the first auditor lens

## Problem

With a correctly-cased `Authorization: Bearer <valid-jwt>`, successful responses are AES-256-GCM encrypted, but **every** 4xx/5xx response is returned verbatim:

```python
# api_service/middleware.py:61,83
if 200 <= response.status_code < 400 and jwt is not None:
    ...  # encrypt
return response   # <-- 401/403/404/422/429/500 land here, plaintext
```

The request half of the middleware is status-agnostic (`:35-43` decrypts for any Bearer JWT), so a client that correctly sent an encrypted request gets a plaintext response back with no signal that protection was dropped. The bodies that fall into this branch are exactly the ones most likely to carry sensitive text: FastAPI `422` validation errors echo submitted field values, `providers_router.py:154-155` returns raw provider exception strings as a `400` detail, and 401/403/429/500 bodies are also cleartext. A second downgrade path exists at `:70-76`, where any `encrypt_payload` failure returns the raw body. The frontend's default plaintext HTTP (#360) makes this directly observable to a passive on-path observer: success bodies are protected, error bodies are not.

This is distinct from #482: there the *scheme casing* makes `_extract_jwt()` return `None`, so even 200s are plaintext and the fix is scheme normalization. Here the JWT is parsed correctly; only the status gate causes the downgrade, and the fix is in the response-encryption decision. It is also distinct from #223 (which quotes `:61` only to describe unbounded body buffering) and from #307 (which is about the *content* of provider error strings, not whether the transport encrypts them). Verified not-duplicate by grepping all 313 open issues for `status_code < 400`, `4xx`, `error response`, `plaintext response`, and `encryption bypass`.

## Why it matters (vision link)

VISION.md:8 makes "JWT + AES-256-GCM" the advertised security boundary; VISION.md:26-27 requires "Safe by default … no secrets in code" and VISION.md:31 names security/secrets as the first audit lens. Application-layer encryption is the *only* confidentiality on the default plaintext transport (#360), so silently removing it for the error class defeats the boundary for some of the most sensitive bodies the API emits. This lives in frozen `api_service/` — there is no `apps/<id>` shape for middleware, so a core change is unavoidable (same exception class as #474/#198/#300).

## Suggested fix

Frozen-core change (state why in Builder notes), one session:

1. In `EncryptionMiddleware.dispatch`, once a valid JWT was extracted on a non-excluded path, encrypt the response body for **all** status codes, not just 200–399 — including `HTTPException` bodies and 422 validation errors. Keep `EXACT_EXCLUDED` / `EXCLUDED_PREFIXES` behavior unchanged.
2. Collapse the two plaintext fall-throughs (`:70-76` and `:83`) into one explicit fail-closed decision: if a request carried a JWT and encryption was expected but failed, emit an unmistakable marker/header (or refuse to serve the body) rather than returning a body that looks unprotected but is indistinguishable from a successful decryption to the client. Ensure the client decryptor handles error bodies consistently.
3. Observe with the API test client (agent.md rule 1 — watch output, don't assert wording): send a valid Bearer request that yields a `422` and one that yields the `providers_router.py:154-155` `400`, and read the raw HTTP bodies with your own eyes — they must be `{"iv": ..., "data": ...}` like the 200 path, with the original error detail recoverable after decryption. Run `python3 tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M1 (a4ce2c7, merged 5924e64): fix + regression/baseline test; targeted suites + sim_observe green.

