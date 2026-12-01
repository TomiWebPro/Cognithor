# [P1] Request-scoped DB connection is a module global shared by every `SecureDbService` — log writes hit the main DB and logging aborts API requests

- Status: done
- Area: security
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `secure_db_service/service.py:13-15` — `_request_cnx` is a module-level `ContextVar`, not per-instance
  - `secure_db_service/service.py:226-240` — `connection()` yields any existing request connection without checking that it belongs to `self`
  - `secure_db_service/service.py:242-254, 256-262, 293-298` — `request_connection()` sets the global; `execute()`/`query()`/`insert()` all funnel through `connection()`
  - `api_service/main.py:136-144` — the HTTP middleware sets that global from `svc.tracker._svc` (the main `data/cognithor.db` connection) for the whole request
  - `api_service/main.py:60-62` — `DbLogHandler` is attached to the root logger, so every `logger.*` call during a request writes through `LogDatabase`
  - `log_service/database.py:13-15, 40-41, 98-112` — `LogDatabase` owns a *different* file (`data/cognithor_logs.db`) but its `insert()` inherits the request connection
  - `log_service/handler.py:16-41` — `DbLogHandler.emit()` does not catch write failures
  - `api_service/middleware.py:56-57, 70-71` — ordinary logging on malformed encrypted bodies happens inside the request
  - `api_service/routers/security_router.py:62-69`; `secure_db_service/service.py:403-414` — the encryption toggle `os.replace`s the DB file while the request connection still holds the old inode

## Problem

`_request_cnx` is declared once at module scope and is shared by **all** `SecureDbService` instances:

```python
# secure_db_service/service.py:13-15
_request_cnx: contextvars.ContextVar[sqlite3.Connection | None] = (
    contextvars.ContextVar("_secure_db_request_cnx", default=None)
)

# secure_db_service/service.py:226-231
@contextmanager
def connection(self):
    existing = _request_cnx.get()
    if existing is not None:
        yield existing          # no check that it is self's connection / self.db_path
        return
```

The API middleware fills that global with the connection to the **main** DB for the duration of every request:

```python
# api_service/main.py:138-143
db_svc = svc.tracker._svc                 # data/cognithor.db
if not db_svc.degraded:
    with db_svc.request_connection():     # sets _request_cnx
        return await call_next(request)
```

`LogDatabase`, however, points at a different file (`data/cognithor_logs.db`, `log_service/database.py:13-15`) and writes via its own `SecureDbService` (`log_service/database.py:98-112` → `service.py:293-298` `insert()` → `connection()`). While a request is in flight it therefore executes:

```
INSERT INTO log_entries (...) VALUES (...)   on data/cognithor.db
```

That table does not exist in the main DB, so SQLite raises `no such table: log_entries`. `DbLogHandler.emit()` (`log_service/handler.py:16-41`) has no `try/except`, and `Logger.callHandlers()` does not swallow handler exceptions, so an ordinary debug log inside a request — e.g. `api_service/middleware.py:57` on a malformed encrypted body — propagates and can abort that request. Audit-log events for API requests never reach the dedicated (possibly SQLCipher-encrypted) log DB; they are silently lost.

Two further consequences follow from the same shared connection:

1. `request_connection()` commits unconditionally (`secure_db_service/service.py:248`), so *every* service that uses `connection()` during the request commits through the tracker's connection. A failed step in a multi-service write cannot be rolled back by its own service.
2. `PUT /settings/security` calls `config_mgr.toggle_encryption()` and then `config_mgr.set_config(...)` inside the same request (`security_router.py:62-69`). `toggle_encryption()` `os.replace`s the DB file and unlinks the old path (`service.py:405-413`), but the request connection still holds the old inode. The `database_encryption_enabled` flag is consequently committed to a file that is already unlinked — the flag never lands in the live DB.

Distinct from open #300 (un-injected plaintext loggers plus destructive `_recover()` on `"not a database"`): here the key and driver can be correct, the trigger is the API request middleware, and the failure is `no such table` plus cross-DB transaction coupling. No open issue mentions `request_connection`, `_request_cnx`, contextvars, or cross-DB connection reuse.

## Why it matters (vision link)

VISION.md:8 — "security is JWT + AES-256-GCM + optional SQLCipher"; VISION.md:26-27 — "Safe by default … no secrets in code" and enforced isolation. Routing log writes into the wrong database silently destroys the audit trail and bypasses the log DB's at-rest encryption policy; an uncaught logging exception turning a routine request into a 500 is the opposite of safe-by-default. VISION.md:22-23 also requires a human to be able to observe every turn — the dropped audit events and the stale-inode flag write are invisible in the simulator and in the API response. Frozen-core exception: apps never build API middleware, `SecureDbService`, or log handlers, so there is no `apps/<id>` shape for this fix (same exception already used by #108/#153/#198/#300/#459).

## Suggested fix

1. Make the request connection instance-scoped: replace the module-level `_request_cnx` with a per-instance `self._request_cnx` (or key the global by `self` / `self.db_path` and reuse only when the stored service *is* `self`). Have `connection()` verify ownership before yielding.
2. In `api_service/main.py:136-144`, register the connection on the service that owns it (`db_svc`), so only that service reuses it.
3. Wrap `DbLogHandler.emit()` (`log_service/handler.py:16-41`) in `try/except Exception` so logging can never abort a request, and confirm log rows land in `data/cognithor_logs.db` (not the main DB) during an API request.
4. For the toggle flow, ensure the config write happens after `toggle_encryption()` with a fresh connection (or perform the write before the file swap), so `database_encryption_enabled` is persisted to the live DB.

Observe, don't assert: with an API request in flight, `tail`/query `data/cognithor_logs.db` and confirm new rows appear there, send a malformed encrypted body and confirm the request still returns normally, then toggle encryption and read `GET /settings/security` plus the on-disk flag in a fresh connection.

## Builder notes
Batch-M1 (a4ce2c7, merged 5924e64): fix + regression/baseline test; targeted suites + sim_observe green.
