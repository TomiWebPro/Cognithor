# [P1] Hardcoded SQLCipher fallback key encrypts databases with a published secret

- Status: open
- Area: security
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `secure_db_service/key_manager.py:9` (`FALLBACK_KEY = "debug_key_please_change_me"`)
  - `secure_db_service/key_manager.py:80-97` (`get_or_create_key()` returns `FALLBACK_KEY` when the keyring cannot store a fresh key)
  - `secure_db_service/key_manager.py:100-118` (`resolve_key()` returns `FALLBACK_KEY` when no keyring/env key exists)
  - `secure_db_service/service.py:137-148,150-161` (`_get_encryption_key()` / `PRAGMA key = '<key>'`)
  - `api_service/database.py:46,63` (default path passes `key_env_var=None`, so there is no env override)

## Problem
The advertised "optional SQLCipher" protection is keyed by a literal committed in source:

```python
# secure_db_service/key_manager.py:9
FALLBACK_KEY = "debug_key_please_change_me"

# :88-97
new_key = secrets.token_hex(length)
if set_key(new_key, service_name, key_name):
    return new_key
logger.error("Could not store encryption key '%s/%s' in keyring. "
             "Falling back to default key.", ...)
return FALLBACK_KEY

# :114-118 (resolve_key)
val = get_key(service_name, key_name)
if val:
    return val
return FALLBACK_KEY
```

On a headless/container host `_keyring_available()` (`:15-22`) is False, so
`set_key()` fails, `get_key()` returns None, and `resolve_key()` hands the
literal to `SecureDbService._get_encryption_key()`, which applies it directly:

```python
# secure_db_service/service.py:160-161
if encryption_key:
    conn.execute(f"PRAGMA key = '{_sql_escape(encryption_key)}'")
```

`ApiConfigManager` passes `key_env_var=None` (`api_service/database.py:46,63`),
so the default code path has no way to supply a real secret instead. The
result is a database that *looks* encrypted but is decryptable by anyone who
has read the repository. `GET /settings/security` reports `keyring_available`
but nothing fails closed when it is false.

## Why it matters (vision link)
VISION.md:8 advertises "security is JWT + AES-256-GCM + optional SQLCipher";
VISION.md:27 requires "no secrets in code"; VISION.md:31 lists "secrets" as a
first-class audit area. A published fallback key collapses the entire
at-rest protection the system claims. This is distinct from #153, which
covers the JWT signing secret and frontend password disclosed by `/settings`,
not the SQLCipher database key.

## Suggested fix
Treat this as a frozen-core security exception (like #108/#152): change
`key_manager.py` so keyring failure **fails closed** rather than substituting
a known string — `get_or_create_key()` / `resolve_key()` should raise a clear
error or return None, and `SecureDbService.connect()` must refuse to open with
a placeholder key. Support one operator-supplied secret for headless installs
(e.g. `COGNITHOR_DB_KEY` passed via the existing `key_env_var` parameter) and
surface a single observable error through CLI/API when encryption is requested
but no real key is available. Update the tests that currently assert
`FALLBACK_KEY == "debug_key_please_change_me"` and that expect silent
fallback. Keep the no-encryption path unchanged.

## Builder notes

