# [P2] Note-lifetime tick is an N+1 over every open note tab on every turn

- Status: done
- Area: waste
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - `core/app/app_manager.py:1057-1073` — `advance_turn()` calls `sync_notes_tabs()` then `_increment_note_counts()` once per turn from both dispatch paths (`core/agent/runner.py:138`, `sim_agent_service/simulator.py:468`).
  - `core/app/app_manager.py:1269-1294` — `_increment_note_counts()` first loads the full tab set (`:1278`) and then, for every `__note__` tab, calls `notes_manager._increment_count(...)` (`:1284`) and `notes_manager._check_and_delete_expired(...)` (`:1285`), closing the tab on expiry (`:1288`).
  - `core/notes/notes_handler.py:152-164` — `_increment_count()` is one `UPDATE agent_notes SET interaction_count = interaction_count + 1 ...` (`:157`/`:162`).
  - `core/notes/notes_handler.py:166-188` — `_check_and_delete_expired()` is one `SELECT interaction_count, max_interactions FROM agent_notes ...` (`:171`/`:176`), plus a `DELETE` when the note expires.
  - `issues/258-unbounded-note-tabs-bypass-context-budget.md` — the number of open `__note__` tabs is unbounded, so N in this N+1 is unbounded.

## Problem

Ticking note lifetimes once per turn is required, but the implementation does it as a per-tab round trip:

```python
# core/app/app_manager.py:1278-1285
for rec in self.list_open_apps(agent_id):
    if rec.app_id == "__note__":
        params = json.loads(rec.params) if rec.params else {}
        note_id = params.get("note_id", "")
        if note_id:
            notes_manager._increment_count(note_id, agent_id)          # 1 UPDATE
            expired = notes_manager._check_and_delete_expired(note_id, agent_id)  # 1 SELECT
```

That is **2 DB operations per open note tab per turn** (3 when a note expires), plus the full `list_open_apps()` scan that starts the loop. Because neither dispatch path scopes a connection for the turn (see #554), each of those operations also opens, keys, WALs, commits and closes its own SQLite/SQLCipher connection. At the 120-note world measured in #258 that is ~240+ connection/commit cycles every turn, all to maintain a counter that produces **no token in the prompt** — the only visible output is the bounded "`⏳ N interactions left`" countdown line at `core/notes/notes_handler.py:287`.

Non-duplication:
- Done #026/#036 removed the hidden *interface-refresh* pass inside `_increment_note_counts`; the state ticking itself was intentionally kept. This finding is about the ticking's N+1 DB cost, not a regression of that fix.
- #258 files only the resulting **token** bloat from unbounded note tabs; it never counts the per-note DB work or connects it to the tick loop.
- #432 is about `_find_tab_by_app_and_label()` doing a full scan on the `execute` path; it mentions the one `list_open_apps()` in this function but its subject and fix are the execute-path finder, not the per-note `UPDATE`/`SELECT` loop.
- #523 counts service *construction* DDL; #554 covers the per-call connection lifecycle generally. Neither names the per-note loop at `app_manager.py:1284-1285` / `notes_handler.py:152-186` or proposes batching the tick.

## Why it matters (vision link)

`VISION.md:24-25` — "every wasted token in `generate_interface()` is paid on EVERY turn"; `VISION.md:33` — "Waste". This is work paid on every turn that yields no visible state, and it scales with the unbounded note tab count (#258). `agent.md` rule 3 makes both dispatch paths the contract: the tick must stay identical in runner and simulator after any fix.

## Suggested fix

Core-local fix (`core/app/app_manager.py` + `core/notes/notes_handler.py` are frozen; no app-shaped equivalent):

1. Add a batch method on `NotesManager` that increments every owned note in the turn with a single `UPDATE agent_notes SET interaction_count = interaction_count + 1 WHERE agent_id = ? AND id IN (...)`, and fetches the expiry state for those notes with one `SELECT ... WHERE agent_id = ? AND id IN (...)`. Keep the owner scoping from #144 intact.
2. Have `_increment_note_counts()` collect the `note_id`s in its existing single `list_open_apps()` pass, then make one batch call instead of two calls per tab; still call `close_tab()` only for notes that actually expired.
3. Make the whole method a cheap no-op when no `__note__` tabs are open (avoid the `list_open_apps()` scan for the common case), and keep returning the same `changed` flag.
4. Combine with the turn-scoped connection in #554 so the batch calls share one connection rather than two.
5. Verify by observation, not assertion (`agent.md` rule 1): open several notes with small `max_interactions`, drive identical turns through `python -m cli_service.server -s` / `tests/sim_observe.py`, and read the rebuilt tabs to confirm countdowns decrease by exactly one per turn and expiry still closes the tab and deletes the note on **both** paths.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.
