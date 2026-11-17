# [P1] `get_agent_context` performs redundant tab refresh/sync passes every turn

- Status: open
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
(leave empty; builder fills in what it did + commit)
