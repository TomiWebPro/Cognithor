# [P1] `get_agent_context` does redundant notes sync/refresh passes every turn

- Status: open
- Area: waste
- Found: 2026-11-16 by cognithor-audit (run #current)
- App/core paths:
  - `core/app/app_manager.py:595-641` (`get_agent_context`)
  - `core/app/app_manager.py:580-593` (`sync_notes_tabs`)
  - `core/app/app_manager.py:566-578` (`refresh_interfaces`)
  - `core/app/app_manager.py:643-657` (`_increment_note_counts` re-lists tabs and calls `refresh_interfaces` again)

## Problem
Context is rebuilt on every agent turn, but `get_agent_context` performs multiple overlapping full-agent scans and interface regenerations when notes are enabled:

```python
self.ensure_persistent_tabs(...)
if notes_manager is not None:
    self.sync_notes_tabs(agent_id, notes_manager)
self.refresh_interfaces(agent_id)
if notes_manager is not None:
    self._increment_note_counts(agent_id, notes_manager)  # refreshes interfaces again internally
if notes_manager is not None:
    self.sync_notes_tabs(agent_id, notes_manager)
records = self.list_open_apps(agent_id)
```

`sync_notes_tabs` lists open apps and may open/close `__note__` tabs; `_increment_note_counts` lists open apps again, mutates note counters/expiry, closes expired tabs, then calls `refresh_interfaces(agent_id)` (a second full regeneration pass). This means extra DB reads/writes and repeated handler `generate_interface()` calls per turn even when note state is unchanged, on top of separate existing issues about render caching and unconditional persistent-tab writes.

## Why it matters (vision link)
`VISION.md`: "Lean and fast: context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." Redundant orchestration adds avoidable per-turn CPU/DB overhead and increases the chance of inconsistent intermediate state; this is paid on every interaction and scales poorly with tab/note count.

## Suggested fix
Restructure `get_agent_context` into a minimal, ordered pass: (1) ensure/sync persistent+note tabs once based on current notes state, (2) perform note lifetime/count progression once (collecting which note tabs changed/expired), (3) regenerate interfaces once (or only for affected tabs) before assembling context. Avoid calling `refresh_interfaces` inside `_increment_note_counts` as a hidden side effect; have it report changes so the caller can refresh intentionally. Keep externally observable behavior identical (same tab set, counters, expiry, and final rendered context) and verify by stepping through a simulator session with notes across turns.

## Builder notes
(leave empty; builder fills in what it did + commit)
