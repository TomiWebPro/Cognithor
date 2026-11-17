# [P1] `get_agent_context()` mutates note lifetimes and does redundant refresh work on every render

- Status: done
- Area: waste
- Found: 2026-11-16 by cognithor-audit (run #manual)
- App/core paths:
  - `core/app/app_manager.py:507-524,579-596`
  - `sim_agent_service/simulator.py:143-169,233-244,321-332`
  - `core/agent/runner.py:74-88`

## Problem
Context assembly is treated as a read/render path but currently performs state mutation and extra I/O:

```python
# core/app/app_manager.py
def get_agent_context(..., notes_manager=None):
    self.ensure_persistent_tabs(...)
    if notes_manager is not None:
        self.sync_notes_tabs(agent_id, notes_manager)
    self.refresh_interfaces(agent_id)
    if notes_manager is not None:
        self._increment_note_counts(agent_id, notes_manager)
    if notes_manager is not None:
        self.sync_notes_tabs(agent_id, notes_manager)
    records = self.list_open_apps(agent_id)
    ...

def _increment_note_counts(...):
    for rec in self.list_open_apps(agent_id):
        if rec.app_id == "__note__":
            ...
            notes_manager._increment_count(note_id)
            expired = notes_manager._check_and_delete_expired(note_id)
            if expired: self.close_tab(rec.id)
    self.refresh_interfaces(agent_id)  # full refresh again
```

Every call to `get_agent_context()` (runner turn start, simulator input handling, and each command branch that emits refreshed context via `_ctx()`/`_context()`) increments note interaction counts, may expire/delete notes, and triggers multiple full interface refresh/sync passes. This makes "observation" advance agent state, can prematurely expire notes during human simulation/debugging, and adds avoidable DB/app work on every rebuilt turn.

## Why it matters (vision link)
VISION.md: "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." Also testing/observability expectations ("observe output") are undermined when viewing context has side effects that change future context.

## Suggested fix
Concrete one-session fix (prefer app/core boundary-respecting change in core tab/context logic, minimal API impact):
1. Separate render from progression: move note interaction ticking/expiry to an explicit "turn advanced" hook invoked once per agent interaction step (e.g. after dispatch/run records the user/assistant turn), not inside every `get_agent_context()` read.
2. Reduce redundant work in `get_agent_context()`: avoid double `sync_notes_tabs` + double full `refresh_interfaces` when no mutation requiring it occurred; refresh only tabs whose params/state changed or compute note tab text from current note data without extra full passes.
3. Keep human-drivable behavior intact by documenting/ensuring simulator emits exactly one progression point per submitted command/batch as appropriate. Verify by observing repeated `{"command":"context"}` calls in `python main.py -s` no longer decrement note lifetimes unexpectedly.

## Builder notes
- Added `AppTabManager.advance_turn(agent_id, notes_manager)` as the explicit once-per-interaction progression hook for note lifetime ticking/expiry+sync (replaces mutation inside renders). `_increment_note_counts` now only triggers a follow-up `refresh_interfaces` when note state actually changed.
- Made `get_agent_context()` a render path: ensures/syncs tabs and refreshes interfaces but no longer increments note counts or does the extra post-tick sync/refresh cycle. (`core/app/app_manager.py`)
- Production runner now advances once per `run()` turn before building context instead of relying on context side effects; removed the redundant caller-side pre-refresh. (`core/agent/runner.py`)
- Simulator now advances once per submitted dispatch batch and removed redundant pre-refresh in `_handle_input`, so context renders inside a command/batch no longer mutate note lifetimes. (`sim_agent_service/simulator.py`)
- Observed: `python3 tests/sim_observe.py` full session output read end-to-end; ad-hoc observed repeated `{"command":"context"}` dispatch reads are render-only w.r.t. `get_agent_context` side effects (progression now occurs only at the explicit dispatch/turn point). No commit created in this workspace.
