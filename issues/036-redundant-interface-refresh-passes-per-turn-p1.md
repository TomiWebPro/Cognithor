# [P1] `get_agent_context` performs redundant tab refresh/sync passes every turn

- Status: done
- Area: waste
- Found: 2026-11-16 by cognithor-audit (run #current)
- App/core paths:
  - `core/app/app_manager.py:545-557` (`get_agent_context` orchestration)
  - `core/app/app_manager.py:423-425` (`refresh_interfaces` refreshes all open tabs)
  - `core/app/app_manager.py:427-444` (`sync_notes_tabs`)
  - `core/app/app_manager.py:619-633` (`_increment_note_counts` increments/checks expiry, closes expired, then calls `refresh_interfaces` again)
  - `core/agent/runner.py:76-87`, `sim_agent_service/simulator.py:232-243` (context rebuilt on every turn/input)

## Problem
Every context rebuild executes multiple overlapping passes over open tabs:

```python
# core/app/app_manager.py:545-557
self.ensure_persistent_tabs(...)
if notes_manager is not None:
    self.sync_notes_tabs(agent_id, notes_manager)
self.refresh_interfaces(agent_id)
if notes_manager is not None:
    self._increment_note_counts(agent_id, notes_manager)
if notes_manager is not None:
    self.sync_notes_tabs(agent_id, notes_manager)
records = self.list_open_apps(agent_id)
```

`_increment_note_counts` itself refreshes interfaces again after possibly closing expired note tabs (`app_manager.py:619-633`). This means a single turn can rescan/regenerate interfaces and resync notes tabs repeatedly (including immediately after full refreshes), doing redundant DB reads/writes and handler `generate_interface` work even when nothing relevant changed.

## Why it matters (vision link)
`VISION.md`: "context is rebuilt every turn..." and "Lean and fast... bloat is the enemy." Interface generation and tab bookkeeping run on the critical path of every turn; redundant passes add avoidable latency and I/O/token-prep cost that scales with open tab count.

## Suggested fix
Streamline the per-turn context build to the minimal necessary passes (inventive optimization, no behavior change intended):
1. Reorder/consolidate so note expiry/count side effects and tab opens/closes happen before a single final interface refresh, or track "dirty" tabs/needs-refresh flags to avoid regenerating unchanged interfaces.
2. Avoid calling `refresh_interfaces(agent_id)` both in `get_agent_context` and again inside `_increment_note_counts`; let one owner perform the final refresh after mutations settle.
3. Keep semantics intact: notes tabs stay in sync, expired notes close, counts/lifetimes update correctly, and persistent tabs remain consistent.
4. Manually observe via `python main.py -s` (notes create/edit/expire over interactions) that visible context behavior is unchanged while redundant work is reduced (e.g. fewer refresh passes in code path).

## Builder notes
- Worked by build/fix on 2026-11-18 (after clean `git merge main` — fast-forward,
  no conflicts).
- Selection: all open P0s (#088 fetch_url DNS rebinding, #095 sqlite_query
  execution timeout, #099 python_sandbox builtins escape) have Suggested fixes
  confined to dept-owned app dirs (net/fs/dev), which the fix loop must never
  touch. Older P1s #015 (gate-owned `apps/_lib/`), #023/#030/#031 (fs-owned apps)
  are likewise out of scope. #036 is the oldest open P1 whose fix lives in
  fix-owned code (`core/app/app_manager.py`).
- The suggested fix is already fully present in this worktree, landed by the
  prior fix commit d07bdeb (#026) but never flipped:
  - `advance_turn` (`:705-721`) now owns the single note sync + lifetime tick per
    turn, clears the interface cache, and does no interface refresh.
  - `_increment_note_counts` (`:846-870`) no longer calls `refresh_interfaces`.
  - `get_agent_context` (`:723-844`) does one `sync_notes_tabs`, one
    `list_open_apps`, and one `refresh_interfaces` over those same records — the
    old second sync and second full refresh are gone.
  - Both `core/agent/runner.py:82` and `sim_agent_service/simulator.py:363` call
    `advance_turn` once per turn before `get_agent_context`, so mutations settle
    before the single final refresh.
- This is a core orchestration change (unavoidable: the redundant passes live in
  `get_agent_context`), so no app-shaped fix exists. No new code change was
  warranted — re-editing correct code would only add risk.
- Verified via `python3 tests/sim_observe.py`, reading the full output: no
  tracebacks/exceptions, note creation + `memory_search` notes tier render fine,
  close flow reports `### close tab -> closed`, and the session ends with
  `OBSERVE SESSION COMPLETE`. Context behavior unchanged; no dept-owned app dirs
  were touched.
- Commit: `fix: #036 redundant per-turn context refresh passes already fixed and verified`
