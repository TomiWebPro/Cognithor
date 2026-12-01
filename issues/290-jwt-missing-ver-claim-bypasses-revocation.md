# [P1] JWTs with no `ver` claim silently bypass the only token-revocation check

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `api_service/auth.py:87-104` — `get_current_user` accepts any correctly signed token with a `sub`; the `ver` check is gated on `token_ver is not None`
  - `api_service/auth.py:44-52` — `create_access_token` always embeds `ver`, so this path is reachable only with a forged token
  - `api_service/database.py:211-228` — `get_token_version` / `increment_token_version`, the entire revocation mechanism
  - `api_service/routers/auth_router.py:52`, `api_service/routers/security_router.py:84-89` — the two legitimate token issuers, both always include `ver`
  - Distinct from #194 (`change_password` never bumps `token_version`), #198 (`PUT /settings` bypasses TTL/algorithm policy), #153 (secret redaction on `GET /settings`) and #182 (the service DB read that supplies the signing secret)

## Problem

The superseded-token defense is skipped entirely when a signed JWT simply
omits the `ver` claim:

```python
# api_service/auth.py:87-104
payload = jwt.decode(token, secret, algorithms=[algorithm])
username = payload.get("sub")
if username is None:
    raise credentials_exception
...
if not config_mgr.user_exists(username):
    raise credentials_exception

token_ver = payload.get("ver")
if token_ver is not None:
    current_ver = config_mgr.get_token_version(username)
    if token_ver != current_ver:
        raise superseded_exception
```

Both legitimate issuers always set `ver` (`auth_router.py:52`,
`security_router.py:84-89`), so a token without it can only come from someone
holding the HS256 signing key. That is a live precondition today: #182 is
still open and shows the service DB (containing `secret_key`) is readable via
`sqlite_query` inside the default FS jail; #153's redaction only closed the
`GET /settings` response channel. With the key, an attacker mints
`{"sub":"admin","exp":<far future>}` and **no `ver` claim**. `get_current_user`
accepts it because `ver` is absent, and `get_token_version` is never called —
so no login, no password rotation (even after #194 is fixed) and no version
bump can ever revoke it. It is a permanent, unrevocable admin credential until
its far-future `exp` or a signing-key rotation.

This is a separate defect from #194: that issue's fix adds
`increment_token_version` to `change_password`, which leaves this
`if token_ver is not None` short-circuit completely untouched. #198 concerns
which config keys may be written, not verification logic.

## Why it matters (vision link)

VISION.md:8 makes JWT the security boundary ("security is JWT + AES-256-GCM +
optional SQLCipher") and VISION.md:27 requires "Safe by default". VISION.md:31
lists secrets/auth as a first-class audit area. A credential that the system's
only revocation mechanism cannot revoke defeats that boundary and the
documented password-rotation recovery path.

## Suggested fix

Core-layer, unavoidable (API auth surface, not app code); same frozen-core
exception already acknowledged for #108/#152/#182/#194:

1. Remove the short-circuit in `api_service/auth.py:100-104`: require the
   `ver` claim and compare unconditionally, e.g.
   `if payload.get("ver") != config_mgr.get_token_version(username): raise superseded_exception`
   (a missing or non-matching `ver` is rejected). Keep the existing
   `credentials_exception` for tokens with no `sub`.
2. Keep #194's fix (bump on password change) and #153's redaction unchanged —
   this closes the bypass in the verification half of the same mechanism.
3. Observe, don't assert, with a temp DB + real auth code: sign a valid token
   with `ver` omitted, confirm it is rejected; sign one with a stale `ver`,
   confirm it is still rejected; log in normally and confirm the fresh token
   with the current `ver` works. Then rotate the password and confirm both
   older tokens are rejected.

## Builder notes
Batch-A (0659bbe/23da763, merged e412e46): fix + regression test (tests/test_batch_a_auth_hardening_fix.py or flipped baseline). Targeted 113 green.

