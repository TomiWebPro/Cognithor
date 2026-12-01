# [P1] bcrypt's 72-byte password limit is unhandled: phantom users, 500s on login and password change

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `api_service/database.py:31-36` — `hash_password` / `verify_password` call raw `bcrypt`
  - `api_service/database.py:185-194` — `create_user` swallows every exception and returns `False`
  - `api_service/database.py:196-203` — `verify_user` calls `verify_password` unguarded
  - `api_service/routers/settings_router.py:27-51` — `_validate_password` has no max length
  - `api_service/routers/settings_router.py:92-106` — `create_user()`'s bool is ignored; `:105-106` returns `{"created": true}` regardless
  - `api_service/routers/settings_router.py:109-125` — `change_password` hashes unguarded
  - `api_service/routers/auth_router.py:45`, `api_service/auth.py:55-60` — `authenticate_user` unguarded

## Problem

This box has bcrypt 5.0.0, which rejects passwords longer than 72 bytes:

```
ValueError: password cannot be longer than 72 bytes, truncate manually ...
```

No layer above it checks or catches that:

```python
# api_service/database.py:31-36
def hash_password(password): return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()
def verify_password(password, hashed): return bcrypt.checkpw(password.encode(), hashed.encode())

# api_service/database.py:185-194
def create_user(self, username, password) -> bool:
    try: ...; return True
    except Exception: return False       # swallows the ValueError

# api_service/routers/settings_router.py:102-106
_validate_password(password)             # only min-8 / upper / lower / digit
if config_mgr.user_exists(username): raise HTTPException(409, ...)
config_mgr.create_user(username, password)   # bool discarded
return {"username": username, "created": True}
```

Two concrete failures:

1. **Phantom user.** `POST /settings/users` with an 80-char password passes
   `_validate_password`, `hash_password` raises, `create_user` returns `False`,
   and the router still answers HTTP 200 `{"created": true}`. `GET
   /settings/users` does not list the account; the caller believes it exists.
2. **500 instead of 401.** `POST /token` with any >72-byte password for an
   existing user makes `verify_user` → `bcrypt.checkpw` raise, which FastAPI
   turns into a 500 rather than the intended 401 (verified with the real
   `ApiConfigManager`: an 11-char password verifies, a 91-char one raises).
   `PUT /settings/users/me/password` with a long new password also 500s after
   the old-password check, so the stored hash is unchanged while the caller
   gets an error.

This is not #194 (JWT revocation after password change), #198 (settings writes
bypassing token policy) or #220 (login rate-limit map growth). No issue in
`issues/` mentions bcrypt, the 72-byte limit or the phantom-user response.

## Why it matters (vision link)

VISION.md:8 "security is JWT + AES-256-GCM + optional SQLCipher" and VISION.md:26-27
"Safe by default ... no secrets in code": the credential boundary silently
disagrees with itself — an account that the API says was created cannot log in,
and malformed auth input takes down the auth endpoint with a 500. VISION.md:22-23
requires the CLI/simulator to depend on a trustworthy API; an auth surface that
lies about user creation breaks that. All code is in frozen `api_service/`, so a
core security change is unavoidable here — state that in the Builder notes.

## Suggested fix

Frozen-core exception, one session, no app changes:

1. Add an explicit `len(password.encode("utf-8")) <= 72` check to
   `_validate_password` (`settings_router.py:27-51`) returning a clean 400, and
   apply the same bound at `POST /token` so a long password yields 401, not 500.
2. Make `create_user` surface failure (propagate a typed error or check its
   bool in the router at `:105` before returning `created: true`); never claim
   success for a user that was not inserted.
3. Wrap `verify_user` / `authenticate_user` so a `ValueError` from bcrypt is a
   normal failed verification (401/403), and guard `change_password`'s
   `hash_password(new_password)` at `:124` with the same bound.
4. Preferred robust alternative: pre-hash inside both `hash_password` and
   `verify_password` (e.g. `base64.b64encode(sha256(password).digest())`, 44
   bytes) so any length is accepted, with a documented migration for existing
   hashes. Do not silently truncate — that collapses distinct passwords.
5. Observe with the FastAPI TestClient: a >72-byte password gets a clean 4xx
   and no phantom user, login with it returns 401 (not 500), and a normal
   password still creates/logs in/changes cleanly.

## Builder notes
Batch-A (0659bbe/23da763, merged e412e46): fix + regression test (tests/test_batch_a_auth_hardening_fix.py or flipped baseline). Targeted 113 green.

