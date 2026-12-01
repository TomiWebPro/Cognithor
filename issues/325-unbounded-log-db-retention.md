# [P2] Log DB grows without bound — retention primitive is dead code

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `log_service/database.py:98-112` — `insert()` appends a row with no row/size cap
  - `log_service/database.py:158-163` — `delete_older_than()` defined but has **zero call sites** in the repo
  - `log_service/handler.py:29-32` — `DbLogHandler.emit()` stores the full `record.getMessage()` and full `traceback.format_exception(...)`
  - `api_service/main.py:62`, `sim_agent_service/simulator.py:117` — both attach `DbLogHandler` to the **root** logger
  - `endpoint/providers.py:168` — `self.log.error(...)` on failed chat requests; `api_service/routers/providers_router.py:137-176,177-` — JWT-gated `/providers/{name}/test` / `/test-model/{model}` routes can be looped

## Problem

Every root-logger record in both the API service and the simulator is inserted
into `log_entries` with no ceiling, and the only retention primitive is never
called:

```python
# log_service/database.py:98-112
def insert(self, entry: LogEntry) -> int:
    return self._svc.insert(
        """INSERT INTO log_entries
           (timestamp, level, folder, file, line, raw_error, message)
           VALUES (?, ?, ?, ?, ?, ?, ?)""", ...)

# log_service/database.py:158-163 — grep finds no caller anywhere
def delete_older_than(self, days: int) -> int:
    cur = self._svc.execute(
        "DELETE FROM log_entries WHERE timestamp < datetime('now', ?)",
        (f"-{days} days",))
```

`DbLogHandler.emit` (`handler.py:29-32`) persists the entire message and the
entire exception traceback (`raw_error`), and `LogService.error/warning/...`
(`log_service/service.py:55-87`) all funnel into the uncapped insert. Failed
provider chats emit a full error string (`endpoint/providers.py:168`), and the
JWT-gated provider test routes can be invoked repeatedly with no call-count or
payload bound. `cognithor_logs.db` therefore grows until disk exhaustion, at
which point all agent DB writes (WAL) and the API fail — an availability failure
of the whole harness. This is a distinct surface from the open named caps:
#220 bounds only the login-rate-limit dict, #223 bounds HTTP request bodies,
#304 bounds stats query scans; none caps the log store itself. #300 concerns
the encryption toggle wiping the log DB, not its growth.

## Why it matters (vision link)

VISION.md:26-27 — "network calls capped, timeouts enforced … Safe by default";
VISION.md:31 lists unbounded resource consumption as a first-class security
lens. The same invariant #220 filed for the in-memory login limiter applies to
the persistent log sink: an attacker-visible, never-pruned store eventually
breaks the human-simulation loop (VISION.md:22-23), which depends on the API.

## Suggested fix

Keep the logging behaviour but bound the store:

1. In `log_service/database.py::insert`, enforce a hard row ceiling and/or TTL
   in the same transaction (e.g. delete rows outside
   `SELECT id ... ORDER BY id DESC LIMIT N`, or invoke the existing
   `delete_older_than()` on a periodic sweep).
2. Bound `message` and `raw_error` widths in `DbLogHandler.emit` /
   `LogService._make_entry` so a single huge traceback cannot dominate.
3. Verify by observation (agent.md rule #1), not assertions: drive repeated
   failing provider tests through the simulator, watch the `log_entries` row
   count plateau and confirm the rendered log still shows the newest entries.
   `log_service/` is frozen core like prior security fixes (#219/#322); note
   the unavoidable core change and why no app-shaped fix exists.

## Builder notes
Batch-M1 (a4ce2c7, merged 5924e64): fix + regression/baseline test; targeted suites + sim_observe green.
