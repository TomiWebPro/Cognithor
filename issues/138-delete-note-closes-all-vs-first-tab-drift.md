# [P2] `delete_note` closes every matching note tab in the simulator but only the first in the runner

- Status: done
- Area: drift
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `sim_agent_service/simulator.py:667-675` (`delete_note`: iterates all open tabs, closes every `__note__` match)
  - `core/agent/runner.py:304-308` (`delete_note`: closes a single tab from `_find_note_tab`)
  - `core/agent/runner.py:466-473` (`_find_note_tab`: returns on first match)

## Problem
The two paths clean up note tabs differently after deleting the same note:

```python
# simulator.py:667-675 — closes ALL matching tabs
notes_manager.delete_note(note_id)
for tab in services["app_tab_mgr"].list_open_apps(agent_id):
    if tab.app_id == "__note__" and json.loads(tab.params).get("note_id") == note_id:
        services["app_tab_mgr"].close_tab(tab.id, agent_id=agent_id)
```
```python
# runner.py:304-308 — closes only ONE
self.notes_manager.delete_note(note_id)
tab = self._find_note_tab(agent_id, note_id)   # returns first match only
if tab:
    self.app_tab_mgr.close_tab(tab.id, agent_id=agent_id)
```

If an agent has more than one open `__note__` tab bound to the same `note_id` (possible via repeated `open_app("__note__", params={"note_id": ...})`), the simulator removes all of them while production leaves duplicates open — orphaned tabs still rendering a now-deleted note. The legacy `_handle_notes_diary_commands` path (`core/agent/runner.py:543-555`) has the same first-only behavior. No existing issue covers this (#052 concerns past-action recording; #072 concerns FS-mutation tabs).

## Why it matters (vision link)
agent.md Testing rules #3: simulator is the contract; divergent tab/label state after an identical command breaks human-step-in equivalence and observability (VISION.md:22-23).

## Suggested fix
Make the runner close all open `__note__` tabs whose `params.note_id` matches the deleted note (loop over `list_open_apps` like the simulator), in both the unified and legacy note handlers. Keep result shapes unchanged. Observe one smoke in `python main.py -s`: open two tabs for one note, delete it, confirm no orphan note tabs remain on the runner path.

## Builder notes
Fixed the simulator/runner parity drift in `core/agent/runner.py` (`AgentRunner._parse_and_dispatch`, `delete_note` branch). The runner previously closed a single note tab via `_find_note_tab` (first match only); it now iterates a snapshot of `list_open_apps(agent_id)` and closes **every** `__note__` tab whose `params.note_id` matches the deleted note, mirroring `sim_agent_service/simulator.py`. Owner-scoping (`get_note(..., agent_id)`) and the `close_tab` `ValueError` guard are preserved; JSON param parsing is guarded against malformed blobs. Result shapes unchanged. The "legacy" note handler referenced in the report no longer exists (removed by the earlier dead-handler cleanup), so only the unified path needed the change. No shared helper was needed (local parity fix), so no `proposals/_lib-requests.md` entry. Verified via `python3 tests/sim_observe.py` (exit 0) and `python3 -m pytest tests/test_apps_file_search.py -q`. Commit: `fix: 138-delete-note-closes-all-vs-first-tab-drift` on `build/test`.
