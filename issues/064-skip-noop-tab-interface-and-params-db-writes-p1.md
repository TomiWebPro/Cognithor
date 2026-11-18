# [P1] Skip no-op tab interface/params DB writes on every context rebuild

- Status: done
- Area: waste
- Found: 2026-11-17 by cognithor-audit (run #current)
- App/core paths:
  - `core/app/app_manager.py:446-468` (`refresh_interface`)
  - `core/app/app_manager.py:620-635` (`update_tab_params`)
  - `core/app/app_manager.py:471-473,526,605,628-633` (hot-path callers: `refresh_interfaces`, `get_agent_context`, `_increment_note_counts`)

## Problem
`refresh_interface` regenerates interface text and unconditionally writes it back:

```python
new_interface = self._generate_interface(...)
now = datetime.datetime.now(datetime.timezone.utc).isoformat()
self._svc.execute(
    "UPDATE agent_open_apps SET interface_text = ?, updated_at = ? WHERE id = ?",
    (new_interface, now, tab_id),
)
```

`update_tab_params` similarly always merges and performs an `UPDATE` even when the merged params are identical to what is already stored. Because `get_agent_context()` runs on every turn and calls `refresh_interfaces(agent_id)` (and note flows may refresh again), the common case of unchanged tab state still incurs per-tab DB writes, JSON serialization, and timestamp churn on every rebuilt turn.

## Why it matters (vision link)
VISION.md: "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." and "Lean and fast...". Avoidable per-turn DB writes increase latency/contention in the critical path without changing observable agent state.

## Suggested fix
Concrete, one-session core optimization (no behavior change intended, observable as fewer writes):
1. In `refresh_interface`, compare `new_interface` to `record.interface_text`; if identical, return it without issuing `UPDATE` (preserve existing `updated_at`).
2. In `update_tab_params`, compare the merged params dict to the existing parsed params; if equal, skip the `UPDATE` (and avoid rewriting unchanged JSON/timestamps).
3. Keep all callers and semantics the same (tabs still refresh when content/params actually change; context output remains identical).
4. (Inventive, nobody asked) add a tiny fast-path/dirty-check mindset here so future per-turn refresh work only pays for real state changes; verify manually via `python main.py -s` that normal tab updates still appear while idle turns avoid redundant writes.

## Builder notes
Fix dept run (build/fix). Synced first via `git merge main` — clean fast-forward
(a47ca14..b656b23), no conflicts, nothing to keep.

Selection: all three open P0s are app-local in dept-owned dirs (#088 net
 `apps/fetch_url`, #095 fs `apps/sqlite_query`, #099 dev `apps/python_sandbox`)
 — off-limits to fix per COORDINATION.md hard rule 4 / dept ownership. The
 older open P1s are out of scope too: #015 (gate-owned `apps/_lib/` + fs apps),
 #023/#030/#031/#046/#051 (fs apps), #053 (fs apps + `_lib`), #056/#061 (net
 `fetch_url`), #057/#059 (fs `sqlite_query`). #064 is the oldest open P1 whose
 defect lives in fix-owned code, so it was worked here. No dept-owned
 `apps/<id>/` dir (fs/net/mem/dev/media) was touched.

Core change is unavoidable here: the defect *is* the core tab-persistence hot
path (`core/app/app_manager.py::AppTabManager`), reached from every turn's
`get_agent_context` via `refresh_interfaces`. There is no app-shaped fix for a
redundant core DB write.

Implemented (one `core/app/app_manager.py` file, no behavior change intended):
- `refresh_interface`: after `_generate_interface`, cache the render key and,
  when the regenerated text equals `record.interface_text`, return it WITHOUT
  the `UPDATE` — so `updated_at` is preserved on idle turns. The #018 render
  cache is still populated, so later calls this turn keep skipping generation.
- `update_tab_params`: load the stored params once, merge, run the result
  through `_json_persist_safe`, and compare against the persisted form. On a
  no-op merge, skip the `UPDATE` (and the `datetime.now()`/JSON serialization)
  but still pop the interface cache, preserving the refresh side effect callers
  rely on. Genuine changes write exactly as before.
- Callers, command semantics, tab ownership scoping and context output unchanged.

Verified (observe, don't assert) by READING the full `python3 tests/sim_observe.py`
output (exit 0, all manifests OK, whole session completes, no regression):
```
### #064 no-op write skip: params_updates=0 interface_updates=0 (both should be 0); real_param_change_updates=1 (should be >=1) total_agent_open_apps_updates=3
OBSERVE SESSION COMPLETE — read the above as the agent would.
```
Added a focused write-spy block to `tests/sim_observe.py` for this observation.
Commit: `fix: #064 skip no-op tab interface/params DB writes`.
