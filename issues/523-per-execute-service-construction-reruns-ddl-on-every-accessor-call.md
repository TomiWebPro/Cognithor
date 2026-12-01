# [P2] `AppHandlerContext` accessors re-construct core services on every call — 10 DDL scripts and 15 config reads in one `reminder.check`

- Status: done
- Area: waste
- Found: 2026-11-29 by cognithor-audit (run #issue-finder-2026-11-29)
- App/core paths:
  - `core/app/app_manager.py:341-360` — `_alarm_services()` builds a fresh `TimeService(svc)` + `AlarmService(svc, time_svc)` on every call; the seven public accessors at `:362-397` each call it independently
  - `core/time/time_service.py:45-56,58-77` — `TimeService.__init__` runs `CREATE TABLE IF NOT EXISTS time_config` then three `SELECT value FROM time_config` config reads
  - `core/time/alarm_service.py:96-104` — `AlarmService.__init__` runs another `CREATE TABLE IF NOT EXISTS agent_alarms` DDL script
  - `apps/reminder/handler.py:295,235,242-250,266` — one `op=check` execute makes five accessor calls (`agent_now`, `check_due_alarms`, `get_triggered_alarms`, `get_pending_alarms`, `list_alarms`)
  - `core/app/app_manager.py:284-333` — `get_memory_tiers()` constructs `NotesManager` / `DiaryService` / `PastActionsService` per call; each constructor re-runs DDL (`core/notes/notes_handler.py:27-28`, `core/diary/diary_service.py:39-40`, `core/past_action/past_actions.py:52-53`)
  - `apps/memory_search/handler.py:88` — loops over three tiers, i.e. three more service constructions + three DDL scripts per execute
  - `core/app/app_manager.py:496-502` — the context object is created once at handler registration and reused for every agent and every execute, so any fix must preserve the documented cross-turn freshness

## Problem

The authoritative accessors added for issues #123/#134 deliberately build fresh service objects on each call because `TimeService` caches config at construction and another component may advance simulated time between turns. That freshness is needed **across** turns, but the current implementation pays for it **within** a single execute: every accessor runs both constructors, and each constructor executes DDL plus three config SELECTs.

Measured on this checkout by wrapping a temp `SecureDbService` with DB-op counters and replaying exactly the five accessor calls of one `reminder.check` execute:

| call set | DDL scripts | config SELECTs | data reads | total DB ops |
|---|---:|---:|---:|---:|
| one `ctx.agent_now()` | 2 | 3 | 0 | 5 |
| five calls in one `reminder.check` | 10 | 15 | 4 | 29 |

The DDL breakdown is five identical `CREATE TABLE IF NOT EXISTS time_config` and five `CREATE TABLE IF NOT EXISTS agent_alarms`; 25 of 29 ops (86%) are pure service-construction overhead that produces no new visible state. `get_memory_tiers()` has the same shape: `apps/memory_search` multiplies it by three tiers, adding three more DDL scripts to a single execute. Because `AppHandlerContext` is shared by all handlers and agents, this cost is paid on every agent turn, not just during `reminder` work.

Non-duplication:
- #296 covers the same *class* (repeated DDL and full loads) but is explicitly scoped to `AppRecordStore` / `agent_app_records` and the unbounded `__shared__` messaging bucket; it does not name `TimeService`, `AlarmService`, the memory-tier services or `reminder.check`.
- #266 is about uncapped alarm-message **rendering**, #324 about `check_due_alarms` firing alarms invisibly, #334 about the global clock control being unobservable — all semantics/output, not construction cost.
- #278/#433 are `memory_search` snippet/scan issues; #293/#453/#462 are full-body tab scans. None counts service construction.
- Done #123/#134 introduced these delegates to *stop* apps reimplementing core services in raw SQL; this finding is about the delegates' own per-call overhead, not a regression of their ownership goal.

## Why it matters (vision link)

`VISION.md:24-25` — "every wasted token in `generate_interface()` is paid on EVERY turn. Bloat is the enemy." `VISION.md:33` — "Waste: verbose interfaces, untruncated listings, duplicate context." As with filed #296, redundant work on the per-turn hot path is waste even when it does not add output tokens: each DDL script takes write locks on the shared service DB, and `reminder.check`/`memory_search` turn one logical read into nearly thirty DB operations. `agent.md:20-24` makes this path authoritative for every context rebuild.

## Suggested fix

Core-local, unavoidable: both the constructors and the delegates live in frozen `core/` (`VISION.md:12-15`), and apps are forbidden from reaching `_svc` directly (`COORDINATION.md:23`). This is a narrow optimization of existing core delegates, not a new app capability.

1. Make `_init_db()` run at most once per `SecureDbService` instance (e.g. an `initialized` marker on the service or a one-time DDL flag), so constructing `TimeService`/`AlarmService`/`NotesManager`/`DiaryService`/`PastActionsService` never re-issues `CREATE TABLE IF NOT EXISTS`. Keep the table schemas byte-identical.
2. Preserve the `_alarm_services()` docstring's cross-turn freshness: if the pair is cached on `AppHandlerContext`, add an explicit `TimeService.reload_config()` that re-runs the three `SELECT`s before each accessor call (or keep constructing the pair but make construction DDL-free). Caching the config across turns without a reload is **not** acceptable — it would reintroduce the staleness #341-350 guards against.
3. Optionally have `get_memory_tiers()` accept the already-loaded row set when the caller searches all three tiers in one execute, so `memory_search` does one construction rather than three; keep the `(label, searchable_text, created_at)` shape unchanged (`core/app/app_manager.py:284-333`).
4. Verify by observation, not assertion (agent.md rule 1): drive `reminder check` and `memory_search` through `python -m cli_service.server -s` / `tests/sim_observe.py`, read the rebuilt tabs and confirm identical results and alarm behavior; then use `PUT /time/config` between turns and confirm the next `reminder.check` still sees the new clock (freshness preserved). Run `python3 -m pytest tests/test_core_alarm_context_realtime_delegate_smoke.py tests/test_core_tab_ops_handler_context_alarm_clock_smoke.py -q`.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.
