# [P1] Regenerate tab interfaces only when inputs change (cache `interface_text` per tab state)

- Status: open
- Area: waste
- Found: 2026-11-16 by cognithor-audit
- App/core paths:
  - `core/app/app_manager.py:186-205,246-266,428-487,507-519,556-575`

## Problem
Context is rebuilt every turn, and the current tab manager eagerly regenerates interfaces even when nothing relevant changed for many tabs:
- `refresh_interface()` always calls `handler.generate_interface(...)` and writes `interface_text`/`updated_at` to DB for the tab (`core/app/app_manager.py:447-487`).
- `refresh_interfaces()` refreshes every open tab for the agent (`489-491`), and `get_agent_context()` performs full refresh passes during context assembly (including sync/refresh cycles around notes; `507-519`) and later refreshes the context-window tab again (`556-575`).
- Handlers such as filesystem/listing/watch views can do non-trivial formatting; even cheap handlers pay Python/DB overhead on every turn for every open tab.

Because the full world is re-rendered each agent turn, redundant regeneration becomes a fixed per-turn tax that scales with open tabs and handler complexity.

## Why it matters (vision link)
VISION.md: "Lean and fast: context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." Reducing unnecessary render/DB work keeps turns responsive and preserves budget for useful state, without changing app semantics.

## Suggested fix
Inventive optimization (one session, core/app-manager scoped, no app rewrites required):
1. Add a lightweight render cache key per tab (e.g. hash of `app_id`, `tab_label`, serialized `params`, `is_persistent`, and any handler-visible version inputs) stored in memory and/or alongside `interface_text`; in `refresh_interface()` skip handler execution and DB write when the key is unchanged and existing `interface_text` is valid.
2. Ensure correctness by invalidating on real mutations: `update_tab_params`, `process_tab_operations` (`_open_tabs`/`_update_tabs`), explicit tab open/close/persistence changes, and any path that alters params/state used by `generate_interface()`.
3. Keep `get_agent_context()` semantics intact (still returns current view) but avoid redundant full-pass regenerations when state did not change between steps in the same turn; prefer targeted refreshes.
4. Observe via `python main.py -s`: repeated context views with no state-changing commands should not rewrite unchanged tab interfaces unnecessarily (can be confirmed by inspecting timestamps/DB writes or adding minimal debug logging during implementation), while state-changing commands still update immediately.

## Builder notes
(leave empty; builder fills in what it did + commit)
