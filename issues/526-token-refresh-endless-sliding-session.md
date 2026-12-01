# [P1] `POST /settings/token/refresh` turns a stolen short-lived JWT into a permanent credential-free session

- Status: done
- Area: security
- Found: 2026-11-29 by cognithor-audit (issue-finder, run #issue-finder-2026-11-29)
- App/core paths:
  - `api_service/routers/security_router.py:79-92` — `refresh_token` endpoint
  - `api_service/auth.py:34-52` — `create_access_token()` mints only `exp` + `ver`; no `typ`/`jti`/`iat`/session-family claim
  - `api_service/auth.py:67-106` — `get_current_user()` is the endpoint's *only* gate (signature/`exp`/user/`ver`)
  - `api_service/routers/security_router.py:12-13,44-53` — the `[0.5, 10.0]`-minute TTL policy this defeats
  - `api_service/routers/settings_router.py:109-126` — `change_password()` never bumps `token_version` (#194)

## Problem

`POST /settings/token/refresh` accepts **any valid access token** as its sole
credential and returns a brand-new access token with a fresh `exp`:

```python
# api_service/routers/security_router.py:79-92
@router.post("/settings/token/refresh")
async def refresh_token(
    config_mgr: ApiConfigManager = Depends(get_config_mgr),
    current_user: str = Depends(get_current_user),   # only a valid access token
):
    version = config_mgr.get_token_version(current_user)
    new_token = create_access_token(
        data={"sub": current_user},
        config_mgr=config_mgr,
        token_version=version,                        # same ver, fresh exp
    )
```

`get_current_user()` (`auth.py:67-106`) only checks signature, `exp`, user
existence and the `ver` claim. `create_access_token()` (`auth.py:34-52`) emits
no token-type, session id, `iat`, `jti`, or refresh-family claim, so a renewed
token is indistinguishable from a fresh login token and carries the current
`ver`. There is no separate refresh secret, no rate limit, no device binding,
and no server-side session record.

Concretely: an operator clamps the token TTL to its 10-minute maximum via
`PUT /settings/security` precisely to bound the blast radius of a leaked token.
An attacker holding any still-valid JWT (e.g. via the already-filed leaks
#108/#285, #252/#255, #153, or browser theft) simply calls this endpoint once
per expiry window; each call returns a new bearer with the same `ver` and a
fresh 10-minute `exp`. The TTL control is therefore meaningless — a single
stolen credential yields indefinite access with no re-authentication. Password
rotation is not a remedy either: #194 shows `change_password()` does not bump
`token_version`, and even if it did, this endpoint re-issues at the *current*
version, so only a global version bump (logging out every user) evicts the
token.

This is distinct from #198, which cites this endpoint only in passing as
someone who "inherits a poisoned TTL" written through the unvalidated
`PUT /settings` route; #198 never identifies the refresh endpoint itself as an
unlimited renewal channel with no independent credential. It is also distinct
from #194 (revocation on password change), #290 (missing `ver` claim), and
#456 (`"nan"` TTL lockout).

## Why it matters (vision link)

VISION.md:8 makes JWT the security boundary ("security is JWT + AES-256-GCM +
optional SQLCipher") and VISION.md:27 requires "Safe by default". A token TTL
is the mechanism that limits credential-theft damage; an unauthenticated,
unthrottled renewal primitive that accepts the stolen token itself nullifies
that boundary. VISION.md:31 lists secrets/auth as a first-class audit area.
The fix is in frozen `api_service/`, so the same unavoidable-core exception
already acknowledged for #108/#152/#182/#194/#198 applies.

## Suggested fix

1. Introduce a distinct refresh credential: a `typ`/`jti` claim plus a
   server-side session record (or a rotating, single-use refresh token bound to
   the user), and have `get_current_user()` reject refresh tokens on normal API
   routes while `refresh_token` requires a refresh token rather than an access
   token.
2. Rate-limit and audit refresh calls per user/session, and invalidate the
   session family on password change (tie in with the #194 `token_version`
   bump) so rotation actually evicts stolen tokens.
3. Observe, don't assert: log in, capture the short TTL, call
   `POST /settings/token/refresh` with the access token (must be rejected),
   then with a real refresh token (must succeed once, rotate, and be capped by
   the session policy). Confirm a stolen pre-rotation token stops working after
   `PUT /settings/users/me/password`.

## Builder notes
Batch-A (0659bbe/23da763, merged e412e46): fix + regression test (tests/test_batch_a_auth_hardening_fix.py or flipped baseline). Targeted 113 green.
