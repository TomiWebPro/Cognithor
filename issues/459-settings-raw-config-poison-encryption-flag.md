# [P1] `PUT /settings` lets any JWT holder poison `database_encryption_enabled` and brick startup / fake encryption state

- Status: done
- Area: security
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `api_service/routers/settings_router.py:17` (`_SENSITIVE_SETTINGS_KEYS` omits `database_encryption_enabled`), `:62-78` (`PUT /settings` writes every key raw, gated only by `Depends(get_current_user)`)
  - `api_service/database.py:159-165` — `set_config()` is an unvalidated `INSERT OR REPLACE INTO api_config`
  - `cli_service/server.py:43-53` — `_check_config_encryption()` returns the raw flag value
  - `cli_service/server.py:56-102` (`detect_db_encryption()` trusts the flag over the DB's real format), `:199-201`, `:229`, `:240`, `:258` (startup applies it)
  - `api_service/main.py:151-157` — module import calls `detect_db_encryption()` and passes the result to `create_app()`
  - `api_service/routers/security_router.py:27` (GET reports the *live service* flag), `:42-76` (the sanctioned toggle route)

## Problem

`PUT /settings` is a generic config writer. It blocks only `secret_key` and skips redacted echoes of three secrets; every other key goes straight to `set_config()`:

```python
# api_service/routers/settings_router.py:17,72-77
_SENSITIVE_SETTINGS_KEYS = frozenset({"secret_key", "encryption_key", "frontend_password"})
...
if "secret_key" in payload:
    raise HTTPException(status_code=400, detail="secret_key cannot be changed via this endpoint")
for key, value in payload.items():
    if key in _SENSITIVE_SETTINGS_KEYS and value == REDACTED:
        continue
    config_mgr.set_config(key, value)   # unvalidated INSERT OR REPLACE
```

`database_encryption_enabled` is absent from that set, so one request `PUT /settings {"database_encryption_enabled":"true"}` rewrites the flag **without calling `toggle_encryption()`** — no key, no driver check, no DB conversion. The only sanctioned writer, `security_router.py:55-71`, does all of those things; this route bypasses them entirely.

Startup then trusts the flag instead of the DB's actual format. `_check_config_encryption()` (`cli_service/server.py:43-53`) returns the stored value, and `detect_db_encryption()` returns it from both its plaintext branch (`:71-75`) and its encrypted branch (`:80-85`), ahead of the driver/file-format evidence. `api_service/main.py:151-157` and `cli_service/server.py:229,240` feed that value into `create_app()`/`ApiConfigManager(use_encryption=...)`.

Concrete consequences on the common plaintext deployment:

- Set the flag to `"true"`; on the next restart the app opens a plain SQLite file through SQLCipher (`data/cognithor.db` was never converted) → `NoEncryptionKeyError` or "file is not a database" → the API cannot boot until someone edits the DB row directly. Persistent, authenticated, one request.
- Do the reverse on an encrypted deployment (`"false"`), and startup opens ciphertext with plain `sqlite3` with the same result.
- Even before any restart, `GET /settings` (`:59`) echoes `"true"` while `GET /settings/security` reports `svc.use_encryption == false` (`security_router.py:27`) — operators get a false "encrypted at rest" signal.

Not a duplicate of #322 (that is `PUT /settings/security` actually declassifying via `toggle_encryption()`), #219 (missing SQLCipher driver fail-closed), #168 (hardcoded fallback key), or #300 (log-DB recovery). None of them covers the generic config writer forging the flag or startup preferring the flag over the real DB format.

## Why it matters (vision link)

`VISION.md:8,26-27,31` — at-rest encryption is a headline security guarantee, "safe by default" and "secrets" are first-class audit lenses; a config flag that lies about it makes every security decision downstream false. `VISION.md:22-23` — a bricked API leaves no turn a human can observe via the simulator. Frozen-core exception: the API auth surface and CLI detection are not app code, so no `apps/<id>` fix exists; builders must flag the exception.

## Suggested fix

1. In `api_service/routers/settings_router.py:62-78`, allowlist writable keys (the benign `api_*` settings) and **never** accept `database_encryption_enabled` — route that key only through `PUT /settings/security`, which already performs the toggle, driver check and key handling. Ideally make `set_config()` itself reject that reserved key for any caller that is not the toggle flow.
2. In `cli_service/server.py:43-102`, decide `use_encryption()` from the DB's actual format/driver first (the SQLite header probe / cipher open already in that function), and treat the config flag only as a hint that must agree — never as an override. Log and surface a mismatch instead of silently picking one.
3. Observe, don't assert: with a fresh plaintext DB, call `PUT /settings {"database_encryption_enabled":"true"}`, confirm the request is rejected (or has no effect), then restart and watch `/health` plus `GET /settings` and `GET /settings/security` agree that the DB is plain-text. Repeat the inverse on an encrypted DB.

## Builder notes
Batch-A (0659bbe/23da763, merged e412e46): fix + regression test (tests/test_batch_a_auth_hardening_fix.py or flipped baseline). Targeted 113 green.
