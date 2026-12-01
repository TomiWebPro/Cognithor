# [P1] `PUT /settings` bypasses JWT expiry and algorithm policy enforced by `/settings/security`

- Status: done
- Area: security
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `api_service/routers/settings_router.py:63-78` (`update_settings`: only `secret_key` is blocked; every other key written raw at `:77`)
  - `api_service/routers/security_router.py:12-13` (`MIN_TOKEN_TTL`/`MAX_TOKEN_TTL`), `:36-53` (validating `PUT /settings/security`), `:79-92` (`POST /settings/token/refresh`)
  - `api_service/auth.py:21-23` (`get_algorithm`), `:26-31` (`get_expire_minutes`), `:44-52` (`create_access_token`), `:89-90` (`jwt.decode` uses the same algorithm)
  - `api_service/database.py:159-164` (`set_config` is an unvalidated `INSERT OR REPLACE`)

## Problem

Two authenticated endpoints write the same `api_config` table, but only one
enforces policy. `/settings/security` clamps the token TTL to
`[0.5, 10.0]` minutes; the generic `/settings` writer accepts any key/value
with no validation beyond the `secret_key` check:

```python
# api_service/routers/settings_router.py:72-77
if "secret_key" in payload:
    raise HTTPException(400, "secret_key cannot be changed via this endpoint")
for key, value in payload.items():
    if key in _SENSITIVE_SETTINGS_KEYS and value == REDACTED:
        continue
    config_mgr.set_config(key, value)        # raw INSERT OR REPLACE
```

Verified on current `main` through the real config/auth code with a temp DB:

- `set_config("access_token_expire_minutes", "525600")` succeeds;
  `get_expire_minutes()` then returns `525600.0`, and `create_access_token`
  (no explicit `expires_delta`) mints a token with `exp` ~1 year out.
  The same value sent to `PUT /settings/security` is rejected with 400.
  `POST /settings/token/refresh` calls `create_access_token` with no override,
  so it inherits the poisoned TTL (`security_router.py:82-88`).
- `set_config("algorithm", "bogus")` is also accepted. `get_algorithm()` feeds
  it to both `jwt.encode` (`auth.py:51`) and `jwt.decode` (`auth.py:90`), so
  every subsequent login and every authenticated request fails with
  `JWSError: Algorithm bogus not supported` until someone repairs the DB
  directly — a persistent global auth lockout.

`issues/153` only redacted the `GET /settings` response and blocked
`secret_key` overwrite; it did not extend the gate to `algorithm` or the TTL
key. `issues/194` concerns revocation on password change, not config policy.

## Why it matters (vision link)

VISION.md:8 makes JWT the security boundary ("security is JWT + AES-256-GCM +
optional SQLCipher") and VISION.md:27 requires "Safe by default". Any holder
of a valid JWT — including one obtained through a lower-privilege flow — can
mint effectively permanent credentials or lock every user out, defeating that
boundary. VISION.md:31 lists secrets/auth as a first-class audit area. The fix
is in frozen `api_service/`, so the same unavoidable-core exception already
acknowledged by #108/#152/#153/#182/#194 applies.

## Suggested fix

1. In `update_settings`, allowlist the keys that may be written through the
   generic endpoint. Never accept `secret_key`, `encryption_key`,
   `frontend_password` or `algorithm`; reject them with 400.
2. Route `access_token_expire_minutes` through the same `MIN_TOKEN_TTL` /
   `MAX_TOKEN_TTL` validation used by `PUT /settings/security` (share one
   validator so the two routes cannot drift again).
3. Restrict `algorithm` to a fixed supported JOSE set (`HS256`, `HS384`,
   `HS512`) in the one place that writes it, if any operator path still needs
   to set it at all.
4. Observe (don't assert) with the real API: a normal settings write still
   works; `PUT /settings {"access_token_expire_minutes":"525600"}` returns 400
   and a refreshed token keeps its bounded TTL; `PUT /settings
   {"algorithm":"bogus"}` returns 400 and subsequent logins still succeed.
   Keep the #153 redaction and #194 revocation behavior unchanged.

## Builder notes
Batch-A (0659bbe/23da763, merged e412e46): fix + regression test (tests/test_batch_a_auth_hardening_fix.py or flipped baseline). Targeted 113 green.
(leave empty; builder fills in what it did + commit)
