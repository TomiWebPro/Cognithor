# [P1] GET /settings returns the live JWT signing secret (and frontend password) to any authenticated user

- Status: done
- Area: security
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `api_service/routers/settings_router.py:39-44` (`GET /settings` returns `config_mgr.get_all_config()` unredacted); also `PUT /settings` at `:47-55`
  - `api_service/database.py:18-27, 91-107, 143-152` (`secret_key` seeded to `secrets.token_hex(32)`; `get_all_config()` returns every `api_config` row)
  - `api_service/auth.py:50-52, 87-104` (that `secret_key` signs/verifies all JWTs and carries token-version revocation)
  - `api_service/routers/providers_router.py` (same pattern: `vars(record)` responses include plaintext `api_key`)

## Problem
`GET /settings` is authenticated but returns the entire `api_config` table verbatim:

```python
# api_service/routers/settings_router.py:39-44
@router.get("/settings")
async def get_settings(
    config_mgr: ApiConfigManager = Depends(get_config_mgr),
    _: str = Depends(get_current_user),
):
    return config_mgr.get_all_config()
```

`get_all_config()` (`database.py:143-152`) includes `secret_key`, which is seeded to a random `token_hex(32)` at `database.py:101` and is the exact HS256 key used by `create_access_token` (`auth.py:50-52`) and `get_current_user` (`auth.py:87-90`). Any valid-JWT holder can therefore read the signing key and forge tokens for any `sub` with a matching `ver`, bypassing the token-version revocation check at `auth.py:100-104`. The response also exposes `frontend_password` (the actual login password) and `encryption_key` when set. `PUT /settings` (`settings_router.py:47-55`) additionally lets an authenticated caller overwrite `secret_key`, invalidating or seizing the whole token surface. The providers router leaks plaintext provider `api_key` values the same way.

## Why it matters (vision link)
VISION.md:8 "security is JWT + AES-256-GCM + optional SQLCipher" and VISION.md:31 "...secrets" / VISION.md:27 "Safe by default ... no secrets in code." Disclosing the signing key to every authenticated caller collapses the entire auth model: JWT forgery defeats per-login revocation and any downstream authorization.

## Suggested fix
Core-layer fix (API auth surface, not an app); flag the frozen-core exception as in #108. In one session: redact `secret_key`, `encryption_key`, `frontend_password`, and provider `api_key` from all `GET` responses (settings and providers), returning only non-sensitive config. Disallow overwriting `secret_key` via `PUT /settings` (or invalidate all tokens if it is ever changed). Observe with a temp DB + TestClient that an authenticated `GET /settings` no longer contains these keys and that forged tokens with a stale `ver` are still rejected.

## Builder notes
Fixed in commit `fix: #153 ...` (api_service/routers/settings_router.py +
providers_router.py). Core-layer change unavoidable (API auth surface, not an
app) — flagging the frozen-core exception like #108. `GET /settings` and all
provider reads/creates/updates now return `***redacted***` for
secret_key/encryption_key/frontend_password/api_key (only present keys
redacted; absent keys stay absent). `PUT /settings` rejects `secret_key` with
400 and skips sentinel-valued echoes so redacted round-trips can't clobber
real secrets; other keys update normally. Provider `PUT` without a fresh
api_key (or with the sentinel) keeps the stored key; explicit new values still
rotate. Trade-off noted: api_key can no longer be *cleared* to null via PUT.
Verified with temp DB + TestClient: unauth GET still 401; authed GET leaks
nothing; PUT secret_key 400 with DB value unchanged; redacted-echo PUT
preserves frontend_password while updating api_host; provider create/list/get/
update all redact while real rotation to sk-new-456 lands in storage.
