# [P1] Any JWT holder can permanently disable at-rest encryption via PUT /settings/security

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `api_service/routers/security_router.py:35-41` — route is gated only by `_: str = Depends(get_current_user)` (identity discarded)
  - `api_service/routers/security_router.py:55-71` — downgrade branch calls `config_mgr.toggle_encryption(enable)` and `endpoint_mgr.log.db.toggle_encryption(enable)` with no key, role or confirmation
  - `secure_db_service/service.py:323-391` — `toggle_encryption`; critically `:348-366` (reads with live key, writes plaintext temp) and `:378-388` (`os.replace` swaps plaintext in, deletes the encrypted backup)
  - `api_service/routers/settings_router.py:92-106` — `POST /settings/users` is likewise auth-only, so any token holder can mint more token holders
  - `api_service/auth.py`, `api_service/database.py` — no role/privilege column exists anywhere in `api_service/` (only an `admin` row is seeded); `get_current_user` is the sole gate

## Problem

`PUT /settings/security` is a global, irreversible **at-rest security downgrade** authorized by "has any valid JWT":

```python
# api_service/routers/security_router.py:35-41
@router.put("/settings/security")
async def update_security_settings(
    payload: dict[str, str],
    request: Request,
    config_mgr: ApiConfigManager = Depends(get_config_mgr),
    _: str = Depends(get_current_user),     # identity discarded, no privilege check
):
...
# :61-65
enable = payload["database_encryption_enabled"].lower() in ("true", "1", "yes")
config_mgr.toggle_encryption(enable)
endpoint_mgr.log.db.toggle_encryption(enable)
```

`toggle_encryption(False)` needs no key and no confirmation. It opens the encrypted DB with the live key, writes the entire contents as plaintext, then destroys the encrypted copy:

```python
# secure_db_service/service.py:378-388
if backup_path.exists():
    backup_path.unlink()
os.replace(self.db_path, backup_path)     # encrypted DB -> .bak
os.replace(temp_path, self.db_path)       # plaintext temp -> live DB
...
backup_path.unlink(missing_ok=True)       # encrypted backup deleted
```

A single request `{"database_encryption_enabled":"false"}` therefore permanently declassifies the JWT signing secret, password hashes and provider credentials in `data/cognithor.db` **and** `data/cognithor_logs.db`, with the recovery copy deleted. There is no admin/role check to stop a low-privilege or self-created user (see `settings_router.py:92-106`), and open #194 (password change does not revoke JWTs) means a former user's token may still work.

## Why it matters (vision link)

VISION.md:8 advertises "security is JWT + AES-256-GCM + optional SQLCipher"; VISION.md:26-27 requires "Safe by default … no secrets in code"; VISION.md:31 names "secrets" as a first-class audit lens. A boundary described as JWT-based is not a boundary when every token holder can switch off at-rest protection for everyone, irreversibly. (Frozen-core exception: this API auth surface cannot be fixed as an app.)

## Suggested fix

1. Add an explicit privilege signal to `api_users` (e.g. `is_admin INTEGER NOT NULL DEFAULT 0`, set only for the bootstrap `admin`) with a migration/default for existing rows.
2. Add `require_admin` to `api_service/auth.py` and apply it to `PUT /settings/security`, `PUT /settings` and `POST /settings/users`; leave plain `get_current_user` on read endpoints.
3. For a downgrade specifically, additionally require a second factor in the payload — current password (`config_mgr.verify_user`) plus explicit `confirm_database_declassification: true` — and return an observable warning in the response.
4. Do **not** alter `toggle_encryption()` mechanics: open #219's driver fail-closed fix must remain intact.
5. Verify with the FastAPI test client: create a non-admin user, call the route with their JWT, confirm 403 and unchanged DB header/driver state and `.bak`; confirm the admin flow still works and the CLI/GET banner agrees.

## Builder notes
Batch-A (0659bbe/23da763, merged e412e46): fix + regression test (tests/test_batch_a_auth_hardening_fix.py or flipped baseline). Targeted 113 green.

