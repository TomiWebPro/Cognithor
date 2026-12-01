# [P1] `SecureDbService.backup()` writes a plaintext, world-readable copy of an encrypted DB (JWT signing secret included)

- Status: done
- Area: security
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `secure_db_service/service.py:421-433` — `backup()` opens the destination with stock `sqlite3.connect` (`:426`) and never sets `PRAGMA key`
  - `secure_db_service/service.py:171-197` — `connect()` *does* set `PRAGMA key` on the source (`:188-189`), proving the destination omission is accidental
  - `secure_db_service/service.py:426` — destination created with the default OS mode (0644) and no `chmod`
  - `endpoint/database.py:867-868`; `log_service/database.py:183-184` — public `Tracker.backup()` / `LogDatabase.backup()` wrappers that call it
  - `api_service/database.py:22, 92-108` — `secret_key` is seeded with `secrets.token_hex(32)` into `api_config` in that same DB; `api_service/auth.py` signs every JWT with it
  - `secure_db_service/key_manager.py:11` — `DEFAULT_KEY_ENV_VAR = "COGNITHOR_DB_KEY"` (the key the backup fails to apply)

## Problem

`backup()` encrypts nothing on the destination side:

```python
# secure_db_service/service.py:421-433
def backup(self, target_path: str | Path) -> None:
    target = Path(target_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    src_conn = self.connect()                    # SQLCipher when use_encryption; PRAGMA key at :189
    try:
        dst_conn = sqlite3.connect(str(target))  # <-- stock sqlite3, NO codec, NO PRAGMA key
        try:
            src_conn.backup(dst_conn)            # <-- SQLite online-backup API copies DECRYPTED pages
            dst_conn.commit()
        ...
```

`sqlite3.Connection.backup()` moves the source's *decrypted* page image into the destination. The source is opened through `self.connect()`, which selects the SQLCipher driver and applies `PRAGMA key` (`:174-189`) when `use_encryption=True`. The destination bypasses all of that: plain `sqlite3.connect`, no key, default umask. The result is a completely normal, unencrypted SQLite file containing the full live schema.

Concretely, with encryption enabled:

1. An operator (or an automation wrapper around `Tracker.backup()` at `endpoint/database.py:867-868`) runs the documented, routine "encrypted DB backup".
2. The `.db` backup can be opened with stock `sqlite3` and no key:
   `SELECT value FROM api_config WHERE key='secret_key'` yields the live JWT signing secret; `api_users.hashed_password` and provider `api_key` rows are equally readable.
3. The file is also created 0644, so any local user or process that can read the backup directory can forge arbitrary JWTs and gain full API authentication — without ever touching the encrypted live DB or passing the FS jail.

This is a silent downgrade of the exact boundary the product advertises: the operator believes the backup is protected by SQLCipher because the source is, and nothing in the API reports otherwise. No attacker access to the API is needed.

## Why it matters (vision link)

VISION.md:8 — "security is JWT + AES-256-GCM + optional SQLCipher". A routine library call silently strips that SQLCipher layer. VISION.md:27 — "Safe by default … no secrets in code"; VISION.md:31 lists "secrets" as a first-class lens: the live signing key ends up in a plaintext, world-readable file. VISION.md:22-23 also requires a human to observe every state through the simulator — a plaintext secret copy produced by a backup is invisible there and in any API response.

Core fix is unavoidable: `SecureDbService`, `Tracker` and `LogDatabase` are frozen security infrastructure, not apps, so there is no `apps/<id>` shape for this (same exception used by #108/#153/#198/#300/#318/#459).

## Suggested fix

1. In `secure_db_service/service.py:421-433`, mirror the source's driver and key on the destination: use `driver = self._get_driver()` to connect, and when `use_encryption` set `PRAGMA key = '<escaped key>'` from `self._get_encryption_key()` (raise `NoEncryptionKeyError` if absent, exactly as `connect()` does at `:177-182`) before `src_conn.backup(dst_conn)`.
2. Create the target with restrictive permissions (`os.open(target, os.O_WRONLY | os.O_CREAT, 0o600)` or `os.chmod(target, 0o600)` immediately after connect), so exposure does not depend on the host umask.
3. Verify by observation (agent.md rule #1), not by wording: with `use_encryption=True`, open the produced backup with plain `sqlite3` and confirm it cannot be read without the key, then reopen with `PRAGMA key` and confirm the tables AND `api_config.secret_key` are intact. Repeat for `Tracker.backup()` and `LogDatabase.backup()`, and `stat` the backup file for mode 600.

Not a duplicate of open #318 (live DB / `toggle_encryption()` `.<epoch>.tmp` file *modes*, never `backup()` or its destination connection), #300 (destructive `_recover()` on the log DB), #322 (HTTP encryption-downgrade through `PUT /settings/security`), #459 (config-write flag poisoning), or #343 (agent model fallback — name collision only). No open issue mentions `backup()` as a confidentiality path.

## Builder notes
Batch-B (8af15d5/7296401, merged 003aa26): fix + regression test; 91 targeted green, sim_observe green. Encrypted-DB live paths structurally covered (no SQLCipher driver on box).
