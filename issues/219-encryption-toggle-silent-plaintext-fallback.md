# [P1] Encryption toggle silently falls back to plaintext SQLite

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (run #13272)
- App/core paths:
  - `secure_db_service/service.py:118-140` (`_get_driver`: ImportError → `self.use_encryption = False`, returns `sqlite3`)
  - `secure_db_service/service.py:296-312` (`_transfer` applies `PRAGMA key` to whatever driver it gets)
  - `secure_db_service/service.py:323-367` (`toggle_encryption`: sets `use_encryption=True`, `_cipher_module=None`, then transfers)
  - `api_service/routers/security_router.py:55-71` (HTTP `database_encryption_enabled` toggle, returns `{"updated": True}`)
  - `cli_service/server.py:231-234` (startup guard that covers only CLI launch, not the HTTP route)

## Problem
Enabling at-rest encryption through the authenticated settings route can silently
produce a **plaintext** database while the API reports encryption as enabled:

```python
# secure_db_service/service.py:134-140
except ImportError:
    logger.warning(
        "Encryption requested but neither pysqlcipher3 nor sqlcipher3 is installed. "
        "Falling back to plain sqlite3."
    )
    self.use_encryption = False      # caller's security request is rewritten
    return sqlite3
```

```python
# secure_db_service/service.py:351-367 (toggle_encryption)
src_conn = self.connect()
self.use_encryption = enable          # True
self._cipher_module = None
if enable:
    dst_key = self._get_encryption_key() or generated_key
    if dst_key is None:
        raise NoEncryptionKeyError(...)
self._cached_key = dst_key
self._transfer(src_conn, temp_path, dst_key, progress_callback)
```

`toggle_encryption()` correctly fails closed when no **key** exists, but never
checks whether an encryption **driver** is installed. With neither
`pysqlcipher3` nor `sqlcipher3` importable, `_transfer()` calls `_get_driver()`
(`:303`), which flips `use_encryption` to `False` and returns plain `sqlite3`.
`PRAGMA key = '...'` (`:307`) is a no-op on that driver, so the full database
dump is written unencrypted to the temp file that replaces the live DB, and the
HTTP caller still gets `{"updated": True}`. `security_router.py:67-69` then
persists `database_encryption_enabled=true`, so later CLI/API banners and
settings reads claim the DB is encrypted. The only guard
(`cli_service/server.py:231-234`) applies to CLI startup flags, so an operator
who enables encryption over HTTP has no protection and no observable failure.

This is **not** #168: that issue was about the source-committed fallback *key*
(now removed, key resolution fails closed). Here the key is real; the missing
optional *driver* causes a separate, silent downgrade to plaintext.

## Why it matters (vision link)
VISION.md:8 advertises "security is JWT + AES-256-GCM + optional SQLCipher";
VISION.md:27 requires "Safe by default ... no secrets in code"; VISION.md:31
lists "secrets" as a first-class audit area. JWT signing keys, password hashes
and provider credentials live in these DBs. A toggle that writes them in the
clear while every status surface says `ENCRYPTED` is worse than no encryption
because operators make security decisions on a false signal.

## Suggested fix
Frozen-core security exception (same class as #168), no app changes:
1. In `_get_driver()`, fail closed when `use_encryption` is True but no cipher
   module imports — raise a clear error (or set degraded state and surface it),
   never flip `self.use_encryption` to False and never return `sqlite3`.
2. Check driver availability at the top of `toggle_encryption()` **before**
   `_transfer()` writes any file, and restore the old flag/module on failure
   (the existing `except` rollback at `:368-375` will then cover it).
3. In `security_router.py`, return a 4xx/5xx with an actionable message when
   encryption cannot be enabled; leave `database_encryption_enabled` unchanged
   on failure so status surfaces stay truthful.
4. Observe, don't assert: with cipher imports forced to fail, call the settings
   route, confirm the error and that no plaintext temp/DB file was produced;
   then with a driver present confirm the toggle still encrypts and the CLI
   banner agrees.

## Builder notes

Fixed in `secure_db_service/` only (allowed area; no `api_service/` or
`endpoint/` edits). Added `NoCipherDriverError` and a side-effect-free
`_import_cipher_driver()` helper in `secure_db_service/service.py`;
`_get_driver()` now fails closed instead of flipping `use_encryption` to
False and returning plain `sqlite3`, and `toggle_encryption()` checks driver
availability before any key generation or temp-file write. Exported the new
error from `secure_db_service/__init__.py`. Because `toggle_encryption()`
now raises, the `security_router` never persists
`database_encryption_enabled=true` and returns an error instead of
`{"updated": true}` — no plaintext DB is produced. Observable check: with no
cipher driver installed, `toggle_encryption(True)` raises
`NoCipherDriverError`, leaves `use_encryption=False`, leaves only the original
DB file (no `.tmp`), and existing rows stay intact; `connect()` with
`use_encryption=True` also fails closed. The API-side step 3 (returning a
clean 4xx with an actionable message) remains a follow-up for the gate/owner
of frozen `api_service/routers/security_router.py`.
- Commit: `fix: 219 encryption toggle fails closed without SQLCipher driver`
