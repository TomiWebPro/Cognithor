# [P1] `PUT /settings/security` persists non-canonical truthy values, bricking startup and falsifying the encryption flag

- Status: done
- Area: security
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `api_service/routers/security_router.py:61` — truthy predicate accepts `"true"`, `"1"`, `"yes"` (case-insensitive)
  - `api_service/routers/security_router.py:67-69` — writes canonical `str(enable).lower()`
  - `api_service/routers/security_router.py:73-75` — the generic loop overwrites the canonical value with the **raw payload string**
  - `secure_db_service/service.py:339-346` — `toggle_encryption()` returns early when `enable == self.use_encryption` (already-encrypted DB is not swapped)
  - `api_service/database.py:159-165` — `set_config()` is an unvalidated `INSERT OR REPLACE INTO api_config`
  - `cli_service/server.py:43-53` — `_check_config_encryption()` accepts **only** `val.strip().lower() == "true"`
  - `cli_service/server.py:56-102` — `detect_db_encryption()` trusts the flag over the DB's real format
  - `api_service/main.py:151-157`, `cli_service/server.py:199-201,229,240` — the detected value is passed to `create_app(use_encryption=...)` / `ApiConfigManager`

## Problem

The sanctioned encryption toggle route parses truthy values with a broader grammar than the startup parser, then throws away its own canonicalization:

```python
# api_service/routers/security_router.py:42,55-75
allowed_keys = {"access_token_expire_minutes", "database_encryption_enabled"}
...
enable = payload["database_encryption_enabled"].lower() in ("true", "1", "yes")
config_mgr.toggle_encryption(enable)
config_mgr.set_config("database_encryption_enabled", str(enable).lower())  # canonical
...
for key, value in payload.items():
    if key in allowed_keys:
        config_mgr.set_config(key, value)   # raw string clobbers canonical
```

On an already-encrypted DB the toggle is a no-op (`service.py:345-346`), so the raw value lands directly in the live `api_config` row while the request still returns `{"updated": True}`. Reproducing both predicates on this checkout:

| payload | route `enable` | canonical write | stored value | startup sees encrypted |
|---|---|---|---|---|
| `"true"` | True | `"true"` | `"true"` | True |
| `"yes"` | True | `"true"` | `"yes"` | **False** |
| `"1"` | True | `"true"` | `"1"` | **False** |
| `"YES"` | True | `"true"` | `"YES"` | **False** |
| `"true "` | False | `"false"` | `"true "` | **True** |

Consequences, all from one authenticated request with no restart in between:

- `"yes"` / `"1"` / `"YES"` on an encrypted deployment: the DB stays encrypted, but the stored flag becomes a value startup reads as `False`. `detect_db_encryption()` returns `False`, `create_app(use_encryption=False)` opens the SQLCipher file with plain `sqlite3`, and the API cannot boot ("file is not a database") until someone repairs the row by hand.
- `"true "` on an encrypted deployment: `enable=False` **does** decrypt the DB (`service.py:378-406` swaps plaintext in and deletes the `.bak`), but the raw `"true "` survives startup's `.strip()` and reports `ENCRYPTED`. The database is openly plaintext while every status signal claims at-rest encryption.

This is distinct from #459 (the generic `PUT /settings` writer forging the flag — that issue cites this route as the *correct* sanctioned path), #322 (an explicit `"false"` downgrade), #456 (the same loop storing a raw non-finite **TTL**, a different key and failure mode), and #461 (stale-inode swap). None covers truthy-value canonicalization on this route.

## Why it matters (vision link)

VISION.md:8 advertises "security is JWT + AES-256-GCM + optional SQLCipher" and VISION.md:26-27 requires "Safe by default … no secrets in code"; VISION.md:31 makes secrets a first-class audit lens. A flag that contradicts the actual DB format makes every downstream security decision false and can permanently brick the API. VISION.md:22-23 — a deployment that will not boot leaves no turn a human can observe via the simulator. Frozen-core exception (agent.md:25 / VISION.md:12-15): this is the API auth/config surface, not an app capability, so no `apps/<id>` fix exists; the builder must flag the exception.

## Suggested fix

1. In `update_security_settings()`, build a normalized payload before writing: for `database_encryption_enabled`, store only `"true"` / `"false"`; for `access_token_expire_minutes`, store the validated finite value. Remove the now-redundant canonical write at `:67-69` and let the `:73-75` loop write only the normalized map. No core edit.
2. Reject non-canonical input with a 400 rather than silently accepting and rewriting it (`payload["database_encryption_enabled"].strip().lower()` must be exactly `"true"` or `"false"`). This directly closes the `"yes"` / `"1"` / `"true "` cases at the boundary.
3. Share one truthy predicate between `security_router.py` and `cli_service/server.py:43-53`, or make `detect_db_encryption()` treat the flag as a hint that must agree with the probed DB format instead of an override (coordinate with the still-open #459; do not duplicate its fix).
4. Observe, don't assert (agent.md rule 1): with a FastAPI test client on an encrypted DB, call `PUT /settings/security {"database_encryption_enabled":"yes"}` and confirm 400 (or, if accepted, that `api_config` holds `"true"`); verify `GET /settings` and `GET /settings/security` agree, then restart and watch `/health` boot. Repeat with `"true "` and with a plaintext DB. Check the DB header/driver, not just the banner text.

## Builder notes
Batch-A (0659bbe/23da763, merged e412e46): fix + regression test (tests/test_batch_a_auth_hardening_fix.py or flipped baseline). Targeted 113 green.
