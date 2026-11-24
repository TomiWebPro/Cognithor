# [P2] `notify` and `memory_search` reach into private core `_svc` and reimplement core services in raw SQL

- Status: done
- Area: vision
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `apps/notify/handler.py:45-47` (private `_svc`), `:58-70` (`_agent_now`), `:77-91` (`app_notify_outbox` table)
  - `apps/memory_search/handler.py:30-32` (private `_svc`), `:56-87` (raw SQL on `agent_notes`/`agent_diary`/`past_actions`)
  - Core services: `core/time/time_service.py`, `core/notes/`, `core/diary/`, `core/past_action/`

## Problem

Beyond the already-filed `reminder` → `AlarmService` case (#123), more apps
bypass core service APIs and reimplement them in raw SQL through the private
`ctx._agent_app_mgr._svc` handle:

```python
# apps/notify/handler.py:58-59
def _agent_now(svc):
    """Mirror TimeService.now() from time_config (no core import)."""

# apps/memory_search/handler.py:56-63
def _tier_rows(svc, agent_id, tier, per_tier_cap):
    if tier == "notes":
        rows = svc.query(
            "SELECT title, content, created_at FROM agent_notes "
            "WHERE agent_id = ? ORDER BY created_at DESC LIMIT ?", ...)
```

- `notify` duplicates `TimeService.now()` and keeps its canonical outbox in a
  private `app_notify_outbox` table, so the delivery queue is state outside
  tabs — a human sees it only via that app's `execute` result snapshot, never
  through a canonical tab.
- `memory_search` reimplements all three core memory-tier reads
  (`notes`/`diary`/`past_actions`) as raw SQL against core-owned tables,
  hard-coding their schemas and sort orders. Any core schema/order change
  silently desyncs the app's results from what the canonical
  `__notes__`/`__diary__`/`__past_actions__` tabs render.

These apps are "extension-only" only on paper: they cannot function without
reaching into frozen core internals (`_svc`, core table names) — the exact
coupling the vision forbids — and their state/results are non-authoritative
relative to the tab model. Distinct from #123 (only `reminder`/`AlarmService`)
and #115 (process-global dict state).

## Why it matters (vision link)

VISION.md:12-15 (extension-only growth, core frozen) and VISION.md:35-36 +
agent.md harness-diff rule 6 (state outside tabs / non-authoritative state a
human cannot observe via the simulator).

## Suggested fix

Core change unavoidable for a clean fix: give `AppHandlerContext` controlled
read APIs — a memory-tier accessor, an agent-clock accessor, and an outbox
helper — so `notify` and `memory_search` delegate and drop `_get_svc`/raw SQL.
`proposals/_lib-requests.md:1030-1112` already requests
`get_memory_tiers` / `agent_now` / an outbox helper; the new finding here is
the vision break (state outside tabs, non-authoritative results), which those
requests do not themselves address. Keep result shapes identical. Observe via
`python main.py -s` that `memory_search` results match the rendered memory
tabs and that `notify` outbox state is reflected in a readable tab, with no
private-handle access.

## Builder notes

Fixed on `build/test` (commit `fix: 134-notify-memory-search-drop-private-svc`).

`core/app/app_manager.py` gains two controlled accessors on `AppHandlerContext`:
- `get_memory_tiers(agent_id, tier, limit)` delegates notes/diary/past_actions
  reads to the authoritative `NotesManager` / `DiaryService` /
  `PastActionsService` (core keeps table names, sort order and expiry rules).
- `app_store(agent_id, app_id)` returns an `AppRecordStore` — a generic,
  agent+app-scoped JSON record store — so app-owned state no longer requires a
  private `_svc` handle or hardcoded SQL. `agent_now()` (already added for #123)
  supplies the authoritative agent clock.

`apps/memory_search/handler.py` now calls `ctx.get_memory_tiers` and deletes its
`_get_svc` helper plus all three raw-SQL tier readers and the core table names.
`apps/notify/handler.py` now calls `ctx.app_store(..., "notify")` and
`ctx.agent_now()` and deletes `_get_svc`, `_agent_now`, `_ensure_table` and the
`app_notify_outbox` SQL. Result shapes are byte-for-byte unchanged; both still
echo their state into their tab via `_update_tabs`, so a human reading the tab
sees the same outbox/search state the app operates on. No `apps/_lib/` edit was
made (the `_lib` requests in `proposals/_lib-requests.md` still stand for gate);
`api_service/`, `endpoint/`, `README.md`, `BATCH-QUEUE.md` and `queues/` untouched.
Per the run's hard rule, `core/` was edited only in the same run as this Status flip.

Verification: `python3 tests/sim_observe.py` exit 0 (`OBSERVE SESSION COMPLETE`,
full output read): memory_search `matches=6 tiers=notes,diary,past_actions` and
notify `delivered=2 failed=0 webhook_seen=2` identical to baseline apart from
random ids/timestamps/temp paths. `python3 -m pytest
tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q` →
21 passed, no new failures.
