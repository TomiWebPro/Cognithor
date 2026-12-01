# [P1] Password rotation does not revoke outstanding JWTs (`token_version` never bumped)

- Status: done
- Area: security
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `api_service/routers/settings_router.py:110-126` (`change_password`, UPDATE at `:122-125`)
  - `api_service/auth.py:100-104` (the `ver` / `get_token_version` superseded check)
  - `api_service/routers/auth_router.py:52` (the only caller of `increment_token_version`)
  - `api_service/database.py:218-228` (`increment_token_version`), `:116-141` (documented "rotate via PUT /settings/users/me/password" remediation)

## Problem
The JWT "superseded token" defense in `auth.py` only fires when the token's
`ver` claim differs from the user's current `token_version`. **Login is the
only place that ever increments that version**; `change_password` rewrites
the password hash but leaves `token_version` untouched:

```python
# api_service/routers/settings_router.py:120-125
if not config_mgr.verify_user(current_user, old_password):
    raise HTTPException(status_code=403, detail="Current password is incorrect")
config_mgr._svc.execute(
    "UPDATE api_users SET hashed_password = ? WHERE username = ?",
    (hash_password(new_password), current_user),
)
return {"updated": True}
```

```python
# api_service/auth.py:100-104 — the only revocation check
token_ver = payload.get("ver")
if token_ver is not None:
    current_ver = config_mgr.get_token_version(username)
    if token_ver != current_ver:
        raise superseded_exception
```

Concretely: an operator who follows the bootstrap warning
(`database.py:133-141`, "store it securely, then rotate via
PUT /settings/users/me/password") rotates the credential, but any JWT stolen
before rotation (see the unauthenticated QR disclosure in #188) stays fully
valid until its natural `exp`. A subsequent legitimate login increments
`token_version` for the *new* token but does not invalidate the attacker's
already-issued token either — both `ver` values can match the bumped version
depending on ordering, so rotation provides no recovery at all. Password
change is advertised as the remediation path and does not remediate.

## Why it matters (vision link)
VISION.md:8 makes JWT the security boundary ("security is JWT + AES-256-GCM +
optional SQLCipher") and VISION.md:27 requires "Safe by default". A stolen
credential that survives the documented rotation defeats that boundary. The
fix is in frozen `api_service/`, not an app — the same unavoidable-core
exception already acknowledged for #108/#152/#182.

## Suggested fix
In `change_password`, after verifying the old password, call
`config_mgr.increment_token_version(current_user)` in the same operation as
the password UPDATE (both are writes on the same service DB), so every token
issued before rotation carries a now-stale `ver`. Observe, don't assert: log
in, rotate via `PUT /settings/users/me/password`, then confirm with the real
API/simulator that the old bearer token is rejected with the superseded-token
error and a fresh login works. Keep `GET /settings` redaction (#153) unchanged.

## Builder notes
Batch-A (0659bbe/23da763, merged e412e46): fix + regression test (tests/test_batch_a_auth_hardening_fix.py or flipped baseline). Targeted 113 green.

