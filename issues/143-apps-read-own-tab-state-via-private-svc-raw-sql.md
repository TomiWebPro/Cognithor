# [P2] Fifteen apps read their own tab state via private core `_svc` raw SQL on frozen `agent_open_apps`

- Status: done
- Area: vision
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `apps/grounding_check/handler.py:91,100-107` (representative: `SELECT app_id, tab_label, params FROM agent_open_apps ...`)
  - `apps/api_diff/handler.py`, `apps/branch_gate/handler.py`, `apps/evidence_passage/handler.py`, `apps/field_extract/handler.py`, `apps/handoff_card/handler.py`, `apps/loop_control/handler.py`, `apps/metric_reconcile/handler.py`, `apps/provenance_check/handler.py`, `apps/relevance_score/handler.py`, `apps/scope_guard/handler.py`, `apps/search_pool/handler.py`, `apps/source_compare/handler.py`, `apps/source_diversity/handler.py`, `apps/stage_digest/handler.py` (same pattern)
  - `core/app/app_manager.py:91-105` (`AppHandlerContext`: only `get_app_config` is public)
  - `core/app/app_manager.py:448` (`list_open_apps` lives on `AppTabManager`, which is never injected into `AppHandlerContext`)
  - `apps_service/database.py:319` (`AgentAppManager` — the injected manager — has no `list_open_apps`)

## Problem
Fifteen handlers recover their own tab state through the private `ctx._agent_app_mgr._svc.query(...)` handle with hardcoded SQL against the frozen core `agent_open_apps` table:

```python
# apps/grounding_check/handler.py:100-107
mgr = getattr(ctx, "_agent_app_mgr", None)
finder = getattr(mgr, "list_open_apps", None)   # does NOT exist on AgentAppManager
if callable(finder):
    rows = finder(agent_id)
if rows is None:                                # always taken in this tree
    query = getattr(getattr(mgr, "_svc", None), "query", None)
    rows = query(
        "SELECT app_id, tab_label, params FROM agent_open_apps "
        "WHERE agent_id = ? ORDER BY opened_at LIMIT ?", (agent_id, 40))
```

The "public" branch above the fallback is dead: `AppHandlerContext` exposes only `get_app_config` (and the raw `_agent_app_mgr`), and the injected `AgentAppManager` has no `list_open_apps` — that method exists only on `AppTabManager`, which is never passed to handlers. All three stacks (`api_service/main.py`, `sim_agent_service/simulator.py`, `cli_service/interactive.py`) inject `AgentAppManager`, so every production/simulator/CLI read of an app's own state goes through private `_svc` + frozen-core SQL. This is distinct from #134 (`notify`/`memory_search` reimplementing time/memory services), #123 (`reminder`/`agent_alarms`), and #119 (double-scan waste in three control apps) — none names these fifteen apps or the `agent_open_apps` raw-SQL read.

## Why it matters (vision link)
VISION.md:12-15 "Growth is extension-only … `core/` … frozen — if a capability seems to need a core change, the app design is wrong" and VISION.md:35-36 + agent.md harness-diff rule 6 (state outside tabs / non-authoritative state a human cannot observe via the simulator). These apps cannot function without frozen-core internals, and a human driving `python main.py -s` has no canonical way to seed/inspect that private-handle path.

## Suggested fix
Core change unavoidable for a clean fix (same conclusion as #115's fix note): give `AppHandlerContext` a controlled read accessor — e.g. `list_open_tabs(agent_id)` / `get_tab_state(tab_label)` — delegating to `AppTabManager.list_open_apps`. Then delete each app's `_svc`/raw-SQL fallback branch and route the "public" branch through the new accessor. Keep result shapes identical. Observe via `python main.py -s` that add→list→restart yields the same tab/execute state with no private `_svc` access. Gate owns `core/` changes.

## Builder notes
Fixed on `build/test` (one commit, subject: `fix: 143-own-tab-state-via-context-accessor`).

The controlled read accessor this issue asks for already landed on `main` in the
earlier #163 fix: `AppHandlerContext.list_open_tabs(agent_id, max_tabs=None)`
delegates to the canonical `AppTabManager.list_open_apps` and returns plain
dicts with the `AgentOpenAppRecord` field names. No new core edit was needed
this run — `core/` and `sim_agent_service/` were left untouched — so only the
app-side half of the fix remained.

Live-tree audit: of the 15 apps named in this issue, only 9 still exist
(`grounding_check`, `branch_gate`, `evidence_passage`, `loop_control`,
`metric_reconcile`, `scope_guard` were removed by earlier gate SPEC merges).
All 9 live carriers were migrated off the private
`ctx._agent_app_mgr._svc.query(...)` handle and the hardcoded `agent_open_apps`
SQL — `api_diff`, `field_extract`, `handoff_card`, `provenance_check`,
`relevance_score`, `search_pool` (two readers), `source_compare`,
`source_diversity`, `stage_digest`. Each own-tab reader is now a single
`ctx.list_open_tabs(...)` call inside try/except; the dead `mgr.list_open_apps`
branch and the `_svc.query` fallback were deleted. Result shapes are preserved
(same dict fields, params still JSON-decoded where they were; `stage_digest`
keeps its `_norm_rows` projection). No `apps/_lib/` edit was made;
`api_service/`, `endpoint/`, `README.md`, `BATCH-QUEUE.md`, `queues/` and all
dept-owned app dirs untouched.

Verification: `py_compile` on all 9 files passed. Because a concurrent run had
uncommitted WIP in the shared worktree (#133/#134: `core/app/app_manager.py`,
`apps/memory_search`, `apps/notify` — not ours, not staged/committed here),
verification was also run in an isolated `HEAD` + our-patch worktree:
`python3 tests/sim_observe.py` exit 0 with `OBSERVE SESSION COMPLETE`, 1424
lines — same line count and observed-summary shape as the clean-tree baseline;
`python3 -m pytest tests/test_core_command_set_parity.py
tests/test_apps_file_search.py -q` → 21 passed, no new failures (baseline 21
passed).
