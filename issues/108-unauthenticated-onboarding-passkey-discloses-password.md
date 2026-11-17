# [P0] Unauthenticated `/onboarding/passkey` discloses the live API login password

- Status: done
- Area: security
- Found: 2026-11-17 by cognithor-audit (run #audit-2026-11-17)
- App/core paths:
  - `api_service/routers/onboarding_router.py:17-35` (`_get_passkey_data`, `:27` `password = config_mgr.get_config("frontend_password") or "admin"`), `:38-41` (base64 encode), `:51-61` and `:64-71` (the two endpoints)
  - `api_service/middleware.py:24-26` (`EXCLUDED_PREFIXES = ["/onboarding"]`)
  - `api_service/main.py:120-134` (every other router's endpoints use `Depends(get_current_user)`; onboarding has none)
  - `cli_service/interactive.py:1068-1074` (`_make_passkey` encodes the same `{host,port,username,password}` blob), `:1093-1111` (confirms `frontend_password` is the actual `api_users` login password)

## Problem

`onboarding_router.py` is the only mounted router whose endpoints carry no `Depends(get_current_user)`, and its path prefix is the only one excluded from the encryption middleware. `GET /onboarding/passkey` therefore returns, to any unauthenticated caller, a base64 "passkey" that decodes to the live login credentials:

```python
# onboarding_router.py:23-35
row = config_mgr._svc.query_one("SELECT username FROM api_users ORDER BY id LIMIT 1")
username = row["username"] if row else "admin"
password = config_mgr.get_config("frontend_password") or "admin"
return {"passkey": _encode_passkey(data), "qr_code": ...}  # base64 JSON
```

Base64 is not protection — the CLI itself decodes this exact structure (`interactive.py:1068-1074`). The payload grants full JWT login via `POST /token`; if `frontend_password` is unset it falls back to hardcoded `"admin"`. The advertised host defaults to `0.0.0.0` (`onboarding_router.py:19`), so this is reachable from the network, not just loopback.

## Why it matters (vision link)

VISION.md:8 "security is JWT + AES-256-GCM…", VISION.md:27 "Safe by default… no secrets in code" and the security lens at VISION.md:31. An unauthenticated credential-disclosure endpoint nullifies the entire JWT/auth design of `api_service`.

## Suggested fix

A core-layer fix is unavoidable (the leak is in the API auth surface, not an app). Require `Depends(get_current_user)` on both onboarding endpoints, **or** replace the reusable password with a short-lived, single-use setup token exchanged once via `/token`. At minimum bind the endpoint to loopback and stop embedding the persistent login password. Note `api_service/` is "frozen" per VISION.md:13-15, but an auth-layer credential leak cannot be fixed app-shaped — flag the exception in the builder notes.

## Builder notes

- Fix applied in `api_service/routers/onboarding_router.py`: added
  `_: str = Depends(get_current_user)` to both `/onboarding/passkey` and
  `/onboarding/passkey.qr` (and imported `get_current_user` from `..auth`).
  The credential-bearing passkey is no longer reachable anonymously — both
  endpoints now carry the same auth guard as every other mounted router in
  `api_service/main.py`.
- Core-layer change was unavoidable (per Suggested fix): the leak is in the
  API auth surface, not an app, so no app-shaped fix exists. `api_service/`
  is "frozen" per VISION.md:13-15, but an auth-layer credential disclosure
  cannot be fixed extension-only — flagging the documented exception.
- Left `api_service/middleware.py` `EXCLUDED_PREFIXES` untouched: that setting
  governs encryption, not authorization; removing it would break the no-body
  passkey responses. Kept the change minimal and focused on the auth gap.
- Bootstrap preserved: the local CLI onboarding (`cli_service/interactive.py`
  `cmd_connection_info` + its own QR-server path) generates the passkey from
  local config directly and does not call these API endpoints, so requiring
  auth here does not strand a fresh client. Authenticated callers still get
  the passkey by design (that is its purpose); residual note: a valid-JWT
  holder can still read the configured password, which is accepted here since
  they are already authenticated.
- Verification (observe, don't assert): `python3 tests/sim_observe.py` exit 0
  — full session ran clean, all manifests OK, no regressions. Focused
  FastAPI TestClient observation on a temp DB: anonymous GET to both endpoints
  → 401 `Not authenticated`, no credentials in body; bogus Bearer token → 401
  `Could not validate credentials`; valid Bearer token → 200 with decodable
  passkey (host/port/username/password) + PNG QR. (`jose`/`qrcode` shimmed with
  installed PyJWT / a stub QR in this dev env — production deps absent here.)
- No dept-owned app dirs (fs/net/mem/dev/media) touched.

