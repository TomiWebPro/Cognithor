# [P1] `access_token_expire_minutes="nan"` passes the TTL validator and permanently locks out all logins

- Status: done
- Area: security
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `api_service/routers/security_router.py:12-13` — `MIN_TOKEN_TTL = 0.5`, `MAX_TOKEN_TTL = 10.0`
  - `api_service/routers/security_router.py:44-53` — `PUT /settings/security` validates the TTL with only `if ttl < MIN_TOKEN_TTL or ttl > MAX_TOKEN_TTL`; no `math.isfinite` check
  - `api_service/routers/security_router.py:73-75` — the loop writes the **raw payload string** (`config_mgr.set_config(key, value)`), not the validated local `ttl`
  - `api_service/auth.py:26-31` — `get_expire_minutes()` re-reads the raw config with bare `float(val) if val else 10.0` (`"nan"` is truthy → returns `nan`)
  - `api_service/auth.py:34-52` — `create_access_token()` builds `exp` via `datetime.now(...) + timedelta(minutes=get_expire_minutes(config_mgr))`, which raises on `nan`
  - `api_service/routers/auth_router.py:31-58` — `POST /token` login calls `create_access_token` with no `expires_delta`
  - `api_service/routers/security_router.py:79-92` — `POST /settings/token/refresh` calls it with no `expires_delta`
  - `api_service/database.py:159-164` — `set_config` is an unvalidated `INSERT OR REPLACE`, so the poisoned row survives restart

## Problem

The one endpoint that *does* validate the token TTL accepts `NaN` because IEEE
`nan` compares false to every bound:

```python
# api_service/routers/security_router.py:44-53
ttl = float(payload["access_token_expire_minutes"])      # float("nan") succeeds
if ttl < MIN_TOKEN_TTL or ttl > MAX_TOKEN_TTL:            # False or False -> passes
    raise HTTPException(status_code=400, ...)
# ...
for key, value in payload.items():                        # :73-75
    if key in allowed_keys:
        config_mgr.set_config(key, value)                 # writes "nan", not ttl
```

Verified against the real `api_service.auth` functions with a fake in-memory
config:

```
config '5'   -> get_expire_minutes() = 5.0   -> token minted OK
config 'nan' -> get_expire_minutes() = nan   -> create_access_token FAILED:
               ValueError: cannot convert float NaN to integer
config 'inf' -> rejected by the ttl > 10.0 bound (400), so NaN is the only
               non-finite value that slips through
```

Reproduction: any valid-JWT holder sends
`PUT /settings/security {"access_token_expire_minutes": "nan"}`. The endpoint
returns `200 {"updated": True}` and persists `"nan"`. From then on every
`POST /token` and every `POST /settings/token/refresh` returns 500; existing
tokens work only until their natural ~10-minute `exp`, after which **nobody in
the deployment can authenticate again**. The bad row is in `api_config`, so a
restart does not clear it — recovery requires direct DB repair.

## Why it matters (vision link)

VISION.md:8/27 makes JWT the security boundary and requires "Safe by default";
VISION.md:31 names secrets/auth as a first-class audit area. A single
authenticated request can permanently destroy that boundary for every user.

Distinct from open #198: that issue is about the *generic* `PUT /settings`
writer skipping policy entirely, and its suggested fix explicitly shares
`PUT /settings/security`'s validator with that route — which would propagate
this bug rather than fix it. Distinct from open #303 (same `nan`-passes-bounds
root cause, but in `/time/config` → `TimeService` cognition, not JWT issuance)
and #322/#194/#290 (encryption toggle, revocation and `ver` claim).

## Suggested fix

1. In `update_security_settings`, reject non-finite values: after `float()`,
   `if not math.isfinite(ttl) or ttl < MIN_TOKEN_TTL or ttl > MAX_TOKEN_TTL:
   raise HTTPException(400, ...)`.
2. Persist the validated value, not the raw payload string — write
   `str(ttl)` (or re-read a normalized value) at `:73-75` so no alternate
   spelling can bypass the validator.
3. Defense in depth in `auth.py:get_expire_minutes`: fall back to `10.0` for
   non-finite/NaN values so a poisoned row from an earlier version cannot lock
   out a deployment after upgrade.
4. Observe (don't assert) via the real API: `PUT /settings/security` with
   `"nan"`, `"inf"`, `"5"` and `"0.1"`; a normal settings write still works,
   NaN/inf return 400, and a subsequent `POST /token` and
   `POST /settings/token/refresh` both mint a token. Fix is in frozen
   `api_service/`; the unavoidable-core exception already acknowledged by
   #108/#152/#153/#182/#194/#198 applies.

## Builder notes
Batch-A (0659bbe/23da763, merged e412e46): fix + regression test (tests/test_batch_a_auth_hardening_fix.py or flipped baseline). Targeted 113 green.
