# [P2] Agent turns open a fresh DB connection per call — no turn-scoped connection on either dispatch path

- Status: done
- Area: waste
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - `secure_db_service/service.py:226-240` — `connection()` does `conn = self.connect()` (`:232`), `conn.commit()` (`:235`), `conn.close()` (`:240`) on every call whenever `_request_cnx` is unset.
  - `secure_db_service/service.py:171-197` — every `connect()` resolves the keyring/env key (`:175`) and re-applies `PRAGMA key` (`:189`), `PRAGMA journal_mode=WAL` (`:192`) and `PRAGMA foreign_keys=ON` (`:194`).
  - `secure_db_service/service.py:256-291` — `execute()`, `execute_script()`, `query()` and `query_one()` all funnel through that per-call `connection()`.
  - `secure_db_service/service.py:13-15,243-254` — `request_connection()` is the only reuse mechanism; its **sole** caller in the repo is the HTTP middleware at `api_service/main.py:142`.
  - `core/agent/runner.py:78,138` and `sim_agent_service/simulator.py:201,468` — both dispatch paths call `get_agent_context()` / `advance_turn()` and all the service reads/writes beneath them without ever entering `request_connection()`.

## Problem

`SecureDbService.connection()` has two modes. If a request-scoped connection is present on the module-level `ContextVar` it yields it; otherwise it opens a brand-new connection, commits and closes it for **every single call**:

```python
# secure_db_service/service.py:226-240
@contextmanager
def connection(self):
    existing = _request_cnx.get()
    if existing is not None:
        yield existing
        return
    conn = self.connect()          # keyring lookup + PRAGMA key/WAL/foreign_keys
    try:
        yield conn
        conn.commit()
    ...
    finally:
        conn.close()
```

Only `api_service/main.py:142` populates `_request_cnx`. Neither agent dispatch path does, so every service DB operation in an agent turn pays a full open → key → WAL → commit → close cycle. One context rebuild alone issues dozens of `query_one`/`execute` calls (`core/app/app_manager.py:853,958,1030,1033,1143` plus the core system-tab handlers and the three alarm reads at `core/agent/runner.py:135`), and the note tick at `app_manager.py:1284-1285` adds two more **per open note tab** (see #555). A typical turn is therefore tens of connection lifecycles; a 120-note world (the size measured in #258) is well over 240.

None of this produces a token in the prompt or new durable state — it is pure per-turn latency on the exact hot path `VISION.md:24-25` targets, and it multiplies the cost of every already-filed "redundant query" issue by a whole connection lifecycle.

Non-duplication:
- #461 is the *opposite* defect: the API middleware's global connection leaks across services. It never observes that the two agent dispatch paths have **no** scoped connection at all.
- #523 counts service *construction* (DDL + config SELECTs) in `AppHandlerContext` accessors; #296 counts `AppRecordStore` DDL. Both describe work done before a query; neither names `service.py:226-240` or the connect/key/WAL/commit/close overhead each query incurs.
- #269/#292/#432 count redundant *queries*, not the connection lifecycle wrapped around each one.

## Why it matters (vision link)

`VISION.md:24-25` — "Lean and fast: context is rebuilt every turn, so every wasted token in `generate_interface()` is paid on EVERY turn." `VISION.md:33` — "Waste". As with filed #296/#523, redundant work on the per-turn hot path is waste even when it adds no output tokens; here each redundant cycle also takes fresh keyring and SQLite/SQLCipher setup on every turn. `agent.md:20-24` makes this path authoritative for every context rebuild on **both** paths ("the simulator is the contract").

## Suggested fix

Core-local fix (apps never construct `SecureDbService`; `COORDINATION.md:23`, frozen-layer exception as in #461/#523):

1. Give each dispatch turn a scoped connection: open one per turn in `core/agent/runner.py` and `sim_agent_service/simulator.py` around `advance_turn()` + the LLM/execute loop + final `get_agent_context()`, and have the services used by that turn share it. **Do not** simply call `db_svc.request_connection()` with the module-global from `api_service/main.py:142` — that would reintroduce #461's cross-DB leak. Either make `_request_cnx` instance-/db-path-scoped first (#461 fix) or add an explicit per-turn connection handle passed to the services.
2. Deduplicate setup inside `connect()`: `PRAGMA journal_mode=WAL` is persistent and need not be re-issued per connection; cache the resolved encryption key (`service.py:161-169` already has `_cached_key` for one branch).
3. Keep transaction semantics identical — a failed step must still roll back only its own write; never widen one turn into a single all-or-nothing transaction.
4. Verify by observation, not assertion (`agent.md` rule 1): drive the same turn through `python -m cli_service.server -s` / `tests/sim_observe.py`, read the rebuilt tabs, and confirm identical context, past actions, alarm behavior and note countdowns before/after. Instrument `connect()` temporarily to count cycles per turn and confirm the drop; then repeat with an API-triggered turn to confirm #461 is not regressed.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.
