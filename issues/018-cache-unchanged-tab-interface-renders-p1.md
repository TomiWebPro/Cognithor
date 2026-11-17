# [P1] Regenerate tab interfaces only when inputs change (cache `interface_text` per tab state)

- Status: done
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
- Fix dept run (build/fix), synced with `git merge main` first (clean fast-forward, no conflicts). This is a core/app-manager optimization — the issue itself is scoped to `core/app/app_manager.py` and there is no app-shaped alternative: per-tab interface regeneration/DB-write is a tab-manager concern, so a core change is inherent (not avoidable). No dept-owned app dirs, `apps/_lib/`, or other forbidden paths touched.
- Selection rationale: the only two open P0s (#088 net-owned `apps/fetch_url`, #095 fs-owned `apps/sqlite_query`) have app-local fixes inside dept-owned dirs — off-limits to the fix dept per COORDINATION.md hard rule 4 / dept ownership. Oldest open P1 #015 needs gate-owned `apps/_lib/` plus dept app dirs — also off-limits. #018 is the oldest open issue fixable purely in non-dept-owned code, so it was worked under "oldest open P0 else oldest open P1".
- Implemented a per-turn interface render cache in `AppTabManager` (`core/app/app_manager.py`): added `_interface_cache` (tab_id -> render-key fingerprint) and `_interface_render_key()` (hash of app_id, tab_label, tab_id, is_persistent, serialized params, handler identity, and app-record fields). `refresh_interface()` now returns the stored `interface_text` without calling `generate_interface()` or writing the DB when the key is unchanged; otherwise it renders, persists, and caches.
- Safety for dynamic system tabs: because `__time__`, `__notes__`, `__diary__`, `__past_actions__`, `__list_apps__`, `__context_window__` interfaces read live service state not expressible in a param key, the whole cache is cleared at the turn boundary in `advance_turn()` (called once per dispatch by both simulator `_dispatch` and production `AgentRunner.run`). Cached entries are also popped on every tab mutation (`open_app` seeds fresh, `close_tab`/`close_tabs_by_app`/`close_all_tabs`, `update_tab_params`, `set_tab_persistence`, `ensure_persistent_tabs` updates, `sync_notes_tabs` deletions) so stale interfaces never survive a state change.
- Observation: `python3 tests/sim_observe.py` exit 0. Compared the full session output to a pre-change baseline with volatile ids/timestamps/temp paths normalized — NO semantic difference. Directly read the post-fix output: dynamic state still updates (memory_search found the newly-written diary entry "shipped zebra release today", cron_job `fired=1`, reminder fired `Due: ... standup`, notify `delivered=1`, past-actions lines present), and `OBSERVE SESSION COMPLETE` printed with no exception. Targeted counter observation: 1st context build = 5 handler renders, 2nd build in the same turn = only 1 new render (the context-window tab, whose params change every build) => 4 redundant renders skipped; after a new turn = 5 renders again (all dynamic tabs refreshed) — confirms dedupe within a turn and fresh state across turns.
- Commit: `fix: #018 per-turn interface render cache skips unchanged tab regeneration`.
