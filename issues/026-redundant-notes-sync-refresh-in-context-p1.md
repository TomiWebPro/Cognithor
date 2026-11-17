# [P1] `get_agent_context` does redundant notes sync/refresh passes every turn

- Status: done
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
- Fix dept run (build/fix). Synced with `git merge main` first — clean fast-forward, no conflicts.
- Selection rationale: all open P0s have app-local fixes inside dept-owned dirs — #088 (`apps/fetch_url`, net), #095 (`apps/sqlite_query`, fs), #099 (`apps/python_sandbox`, dev) — off-limits to the fix dept per COORDINATION.md hard rule 4 / dept ownership. Older open P1s are also off-limits (#015 needs gate-owned `apps/_lib/` + fs/net apps; #023 is `apps/file_watch`, fs). #026 is the oldest open issue whose fix lives purely in non-dept-owned code, so it was worked under "oldest open P0 else oldest open P1".
- Core change was unavoidable: the redundant passes are in `get_agent_context`/`advance_turn`/`_increment_note_counts` in `core/app/app_manager.py` (shared tab-manager code owned by the fix dept). No app handler is involved, so there is no app-shaped alternative. No dept-owned app dirs, `apps/_lib/`, or other forbidden paths touched.
- Implemented (all in `core/app/app_manager.py`): (1) `get_agent_context` now loads the tab set once and refreshes interfaces on those same in-memory records instead of calling `refresh_interfaces()` (which re-listed every tab) and then re-listing again for assembly — 3 full `list_open_apps` scans reduced to 1 (+1 inside `sync_notes_tabs`). (2) `refresh_interfaces` accepts an optional `records` list and updates each record's `interface_text` in place, so a caller that already loaded tabs avoids a second scan. (3) `advance_turn` drops the redundant second `sync_notes_tabs` (the tick already closes expired note tabs). (4) `_increment_note_counts` no longer calls `refresh_interfaces` as a hidden side effect; it returns a `bool` "changed" report and leaves the single regeneration to the following `get_agent_context`.
- External behavior preserved: same tab set, counters, expiry and final rendered context; note-lifetime ticking still happens only at the `advance_turn` boundary.
- Observation (READ, not asserted): `python3 tests/sim_observe.py` exit 0, 680 lines, `OBSERVE SESSION COMPLETE` with no exception. Compared full post-fix output to a pre-change baseline with volatile ids/timestamps/temp paths/git hashes normalized — NO semantic difference (dynamic state still updates: memory_search found the new diary entry, cron_job `fired=1`, notify `delivered=1`, past-actions lines present). Focused multi-turn note observation: countdown rendered 9 -> 8 -> 7 interactions with fresh `interface_text` stored on the `__note__` tab (`Auto deletes in ...`), confirming the removed hidden refresh leaves no stale note text.
- Commit: `fix: #026 collapse redundant notes sync/refresh passes in get_agent_context`
