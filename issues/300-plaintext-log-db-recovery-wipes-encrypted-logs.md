# [P1] Plaintext-default `LogDatabase` + auto-`_recover()` silently delete the encrypted audit log on first provider use / `onboarding status`

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `endpoint/manager.py:27-38` (encryption-aware `self.log`) vs `:41-47` (`HttpProvider(record)` drops it)
  - `endpoint/providers.py:102-105` — `self.log = log_service or LogService()`
  - `log_service/database.py:13-15, 20-41, 43-47, 49-74` — shared default path + destructive recovery
  - `secure_db_service/service.py:196-204` — raises `"file is not a database"` on wrong driver/key
  - `cli_service/onboarding.py:132-157` — plaintext-first probe loop in `cmd_status`
  - `cli_service/interactive.py:85-89` vs `:299-300` — same mismatch in CLI mode
  - `api_service/routers/security_router.py:62-65` — toggles only `endpoint_mgr.log.db`

## Problem

`EndpointManager` deliberately builds an encryption-aware logger when a `SecureDbService` is present:

```python
# endpoint/manager.py:30-33
elif svc is not None:
    self.log = LogService(database=LogDatabase(use_encryption=svc.use_encryption))
```

but the first chat creates a provider that never receives it:

```python
# endpoint/manager.py:46
self._instances[name] = HttpProvider(record)

# endpoint/providers.py:103-105
def __init__(self, record: ProviderRecord, log_service: Optional[LogService] = None):
    self.log = log_service or LogService()   # -> LogDatabase(use_encryption=False)
```

`LogDatabase.__init__` immediately calls `_init_db()` (`log_service/database.py:40-41`) against the **same** default path (`data/cognithor_logs.db`, `:13-15`). With an encrypted file present, plain `sqlite3` raises `file is not a database` (`secure_db_service/service.py:196-204`) and `_init_db` treats that as corruption:

```python
# log_service/database.py:71-74
except Exception as e:
    err = str(e).lower()
    if "not a database" in err or "file is not a database" in err:
        self._recover()

# log_service/database.py:43-47
def _recover(self) -> None:
    if self.db_path.exists():
        logger.warning("Log database corrupted, deleting and recreating: %s", self.db_path)
        self.db_path.unlink()
```

Result: the first provider use **deletes the encrypted audit log and recreates it as plaintext**; subsequent provider failures then write the full request URL and exception text into the cleartext DB (`endpoint/providers.py`, `_request_target()` / error logging path). No encryption toggle or missing driver is required — the key and SQLCipher driver can both be fine.

The read-only diagnostic has the same effect. `cmd_status` probes plaintext first:

```python
# cli_service/onboarding.py:147-157
for try_enc in [False, True]:
    cnt = _check_log_db(try_enc)   # _check_log_db -> LogDatabase(use_encryption=use_encryption)
```

so `python -m cli_service.onboarding status` unlinks the encrypted log DB and prints a normal-looking row count for the fresh plaintext file. The same happens on a transient wrong `COGNITHOR_DB_KEY` at startup: a recoverable key error becomes permanent log loss.

This is distinct from open #219 (`toggle_encryption()` missing SQLCipher driver → silent plaintext fallback): here the driver and key are correct and no toggle route is involved; the downgrade comes from un-injected logger objects plus an unconditional `unlink()`. It is also distinct from #168 (hardcoded fallback key), #182 (read-only disclosure via `sqlite_query`) and #223 (in-flight HTTP body buffering).

## Why it matters (vision link)

VISION.md:8 — "security is JWT + AES-256-GCM + optional SQLCipher"; VISION.md:26-27 — "Safe by default … no secrets in code"; VISION.md:31 — "Security: … secrets in code". A diagnostic command and an ordinary chat turn silently defeat at-rest encryption and destroy the audit trail, which is the opposite of safe-by-default. VISION.md:36 also requires behavior a human can observe via the simulator; this data loss happens in construction, before any observable tool call.

## Suggested fix

1. Pass the existing logger into every provider instance — `HttpProvider(record, log_service=self.log)` at `endpoint/manager.py:46`; do the same for `EndpointManager(tracker=tracker)` at `cli_service/interactive.py:300` by passing `log_service=log_svc` (the encrypted one built at `:85-89`).
2. Make recovery fail closed: replace the `unlink()` in `LogDatabase._recover()` (`log_service/database.py:43-47`) with a descriptive exception naming the likely wrong-key/plain-driver cause; require an explicit operator action to clear a DB. Never delete on `"not a database"`.
3. In `cli_service/onboarding.py:147-171`, detect encryption without constructing a plaintext writer — check the SQLite header magic (`SQLite format 3\0`) or read `database_encryption_enabled` from the main DB, then construct `LogDatabase` once with the matching flag. Never probe plaintext-first.
4. In `api_service/routers/security_router.py:62-65`, toggle encryption for every `LogDatabase` instance (manager log, tracker log and cached providers), not just `endpoint_mgr.log.db`, so the flag and on-disk state cannot diverge.

Observe, don't assert: with encryption enabled, run one chat turn and `python -m cli_service.onboarding status`, then confirm `data/cognithor_logs.db` still has the SQLCipher header and all prior log rows.

## Builder notes
Batch-B (8af15d5/7296401, merged 003aa26): fix + regression test; 91 targeted green, sim_observe green. Encrypted-DB live paths structurally covered (no SQLCipher driver on box).

