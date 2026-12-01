# [P1] Case-sensitive `Bearer` check in encryption middleware lets authenticated requests bypass AES-256-GCM entirely

- Status: done
- Area: security
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `api_service/middleware.py:95-99` — `_extract_jwt()` requires the exact-case prefix `auth.startswith("Bearer ")` and returns `None` for any other casing of the auth scheme
  - `api_service/middleware.py:35-43` — request decryption is gated on `jwt is not None`, so a non-exact scheme never decrypts an incoming payload
  - `api_service/middleware.py:61-69,77-83` — response encryption is likewise gated on `jwt is not None`; when it is `None` the raw `resp_body` is returned by `Response(...)` at `:77-81`, unencrypted
  - `api_service/auth.py:11,67-71` — `oauth2_scheme = OAuth2PasswordBearer(tokenUrl="token")` and `token: str = Depends(oauth2_scheme)` — FastAPI 0.142.2 matches the scheme with `scheme.lower() != "bearer"` (`fastapi/security/oauth2.py`, `OAuth2PasswordBearer.__call__`), i.e. **case-insensitively**
  - `api_service/main.py:134` — `app.add_middleware(EncryptionMiddleware)`, so this runs on every non-excluded request
  - `api_service/encryption.py:11-12` — `derive_key(jwt)` (the key mechanism is a separate finding, #474)

## Problem

The two halves of the API disagree about what a bearer header is. Authentication
uses FastAPI's `OAuth2PasswordBearer`, which lowercases the scheme before
comparing it to `"bearer"`. Payload encryption uses a hand-rolled, exact-case
prefix match:

```python
# api_service/middleware.py:95-99
def _extract_jwt(request: Request) -> str | None:
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):          # exact case only
        return auth[7:]
    return None
```

```python
# fastapi/security/oauth2.py (v0.142.2) — OAuth2PasswordBearer.__call__
scheme, param = get_authorization_scheme_param(authorization)
if not authorization or scheme.lower() != "bearer":   # case-insensitive
    raise self.make_not_authenticated_error()
return param
```

RFC 7235 defines the auth scheme as case-insensitive, and clients/proxies do
emit `bearer` and `BEARER`. With `Authorization: bearer <valid-jwt>`:

1. `get_current_user()` authenticates normally and the endpoint returns 200 with
   the real body (`api_service/auth.py:67-106`).
2. `_extract_jwt()` returns `None`, so `api_service/middleware.py:61` skips the
   encryption branch and `:77-81` returns the plaintext response body.

Observed difference for the same valid token, same endpoint, only the header
scheme casing changed:

```
Authorization: Bearer <jwt>  -> 200 {"iv": "...", "data": "..."}      (encrypted)
Authorization: bearer <jwt>  -> 200 {"user": "admin", "payload": ...} (PLAINTEXT)
Authorization: BEARER <jwt>  -> 200 {"user": "admin", "payload": ...} (PLAINTEXT)
```

Incoming encrypted request bodies are also never decrypted for such clients
(`:35-43`), so they fail validation or are processed as raw ciphertext JSON.

This is an opportunistic-encryption downgrade, not merely an interop nuisance:
an on-path proxy that rewrites only the scheme's case can strip the AES-GCM
layer from every response while the client still authenticates successfully and
has no signal that protection was lost. The frontend's default plaintext HTTP
(#360) makes the downgrade directly exploitable by a passive observer.

Verified not-duplicate: `grep -ril 'case-insensitive\|Bearer scheme\|scheme.lower\|plaintext response\|downgrade\|encryption bypass' issues/` finds no issue naming this mechanism. #474 covers the *key derivation* (`sha256(jwt)`) and even cites `middleware.py:95-99` only as the token read site, not the exact-case match. #219 (done) and #475 are about *at-rest* SQLCipher fallbacks; #198 is about config poisoning of algorithm/TTL; #223 is unbounded body buffering; #108/#285 are the passkey disclosure; #252/#255/#282/#209 are secret echoes. None of them is about the scheme-casing mismatch that disables transport encryption for an otherwise valid request.

## Why it matters (vision link)

VISION.md:8 — "security is JWT + AES-256-GCM + optional SQLCipher". Here the
AES-GCM half silently disappears for a header variation the auth layer accepts,
so the advertised protection is not reliable. VISION.md:26-27 — "Safe by
default … no secrets in code": a single-byte header mutation downgrades
confidentiality for every response. VISION.md:31 names security/secrets as the
first audit lens. This lives in `api_service/`, which has no `apps/<id>`
shape, so it cannot be an app-shaped fix — same frozen-core exception already
used by #474/#198/#300.

## Suggested fix

1. Make both paths extract the credential identically. In
   `api_service/middleware.py`, replace the hand-rolled `startswith` with
   `fastapi.security.utils.get_authorization_scheme_param(...)` and
   `scheme.lower() == "bearer"`, or share one helper between `auth.py` and
   `middleware.py`. Include the same "missing scheme" handling as
   `OAuth2PasswordBearer` so both accept and reject the same header set.
2. Prefer making encryption mandatory for non-excluded paths: if no bearer
   scheme is recognized, return 401 before calling the handler, instead of
   opportunistically serving plaintext at `middleware.py:77-81`. This removes
   the downgrade path rather than only narrowing it.
3. Verify by observation, not assertion: drive `create_app()` with `TestClient`
   twice with the same valid JWT, once as `Bearer` and once as `bearer`; read the
   two raw response bodies and confirm both are `{"iv", "data"}` envelopes with
   no field echoed in cleartext. No wording snapshots.

## Builder notes
Batch-M1 (a4ce2c7, merged 5924e64): fix + regression/baseline test; targeted suites + sim_observe green.

