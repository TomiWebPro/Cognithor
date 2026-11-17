# [P1] Skip no-op tab interface/params DB writes on every context rebuild

- Status: open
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
(leave empty; builder fills in what it did + commit)
