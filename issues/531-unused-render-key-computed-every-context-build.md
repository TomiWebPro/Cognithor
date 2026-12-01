# [P2] #217's cache fix computes a throwaway SHA-256 render key for every tab on every context rebuild

- Status: done
- Area: waste
- Found: 2026-11-29 by cognithor-audit (issue-finder, run #issue-finder-2026-11-29)
- App/core paths:
  - `core/app/app_manager.py:958` — `render_key` computed unconditionally at the top of `refresh_interface()`
  - `core/app/app_manager.py:585-617` — `_interface_render_key()`: full `json.loads` + `json.dumps(sort_keys=True, default=str)` + SHA-256 + registry lookup
  - `core/app/app_manager.py:965-966` — cache hit is explicitly forbidden for system (`__*`) tabs
  - `core/app/app_manager.py:1010-1023` — `refresh_interfaces()` visits each passed record exactly once
  - `core/app/app_manager.py:1132` — the #217 fix clears `_interface_cache` at the top of every `get_agent_context()` build
  - `core/app/app_manager.py:1140,1247` — the only tab refreshed twice in a build is `__context_window__`, a system tab
  - `core/app/app_manager.py:696-708` — `open_app()` seeds cache entries for system tabs that `:965-966` can never read
  - `core/app/app_manager.py:978` — a second full `_get_params_dict()` (`json.loads`) after the key computation
  - `core/agent/runner.py:139,224` — production builds the context twice per turn

## Problem

The fix for done #217 made the #018 interface cache valid for one context build by clearing it at the top of every build and forbidding hits for system tabs. Its builder notes claim this "preserv[es] within-build reuse for ordinary app tabs". On the actual `get_agent_context()` path there is no such reuse: the render key is computed on every call and then thrown away.

```python
# core/app/app_manager.py:953-978 (refresh_interface, HEAD line numbers)
record = self.get_open_app(tab_id, agent_id=agent_id)     # :954
render_key = self._interface_render_key(record)          # ALWAYS computed, then discarded on this path
cached = self._interface_cache.get(tab_id)
if (cached is not None and cached[0] == render_key
        and not self._is_system_app(record.app_id)):      # system tabs can never hit
    ... return cached text ...
is_system = self._is_system_app(record.app_id)
app_record = None if is_system else self._app_registry.get_app(record.app_id)
params = self._get_params_dict(record.params)             # second full json.loads
```

Proof that the key is never consumed on a build:

1. `get_agent_context()` clears the cache at `:1132`, so the first `refresh_interface()` for every tab sees `cached is None`.
2. `refresh_interfaces(agent_id, records=records)` at `:1140` loops over `records` once (`:1020-1023`), so no ordinary tab is refreshed twice within that build.
3. The only second refresh in the same build is `cw_interface = self.refresh_interface(cw_record.id, ...)` at `:1247`, and `__context_window__` is a system tab that `:965-966` refuses to serve from cache.
4. `ensure_persistent_tabs()` / `sync_notes_tabs()` run at `:1133-1135` and seed cache entries via `open_app()` (`:696-708`), but the tabs they create are also `__*` system tabs — unreachable as hits.
5. Outside builds, `process_tab_operations()` calls `refresh_interface()` at `:951` only *after* `update_tab_params()` changed the params, so the newly computed key differs from the cached one and misses too.

Cost: with N open tabs (unbounded — open #259), every build pays N+1 full `_interface_render_key()` calls — each one `json.loads` of the tab params, a `json.dumps(sort_keys=True, default=str)` of the whole payload, a SHA-256, and a registry lookup — plus a second `json.loads` at `:978`. Production builds twice per turn (`runner.py:139`, `:224`), so ~2N+2 discarded serialize/hash operations and ~4N full param decodes per turn. When a tab carries a multi-megabyte working dataset (`data_join`/`data_profile`, open #302, or a persisted full result, #053/#056/#059/#065), one tab alone can force megabytes of throwaway JSON work on every turn. This is pure CPU/allocation, byte-identical output — the same file-worthy class as #267/#298/#528.

This is distinct from #528 (`_format_section()` slices and the duplicate full-context join in `get_agent_context()`), #298 (CW fixed-point loop joins), #269 (the per-tab `get_open_app()` SELECT that precedes this code), #018/#217 (the cache's original design and the correctness fix; neither observes that the key is now dead on this path), and #302 (the large params that amplify the cost). None names `:958`/`_interface_render_key()`.

## Why it matters (vision link)

VISION.md:24-25 — "context is rebuilt every turn, so every wasted token in `generate_interface()` is paid on EVERY turn. Bloat is the enemy"; VISION.md:27 — "Lean and fast"; VISION.md:33 — "Waste: verbose interfaces, untruncated listings, duplicate context". Both dispatch paths funnel through `get_agent_context()` (agent.md rule 1; `simulator.py:201`), so the duplicate serialization is paid in rehearsal and production alike. The wasted work scales with tab count and with the largest open tab — the exact dimensions the repo already treats as unbounded (open #259, #302).

## Suggested fix

Core change is unavoidable: `refresh_interface()` and the cache live in frozen `core/app/app_manager.py`, not in an app.

1. Make the render key lazy in `refresh_interface()` — check `_interface_cache` and the system-tab bypass first, compute `_interface_render_key(record)` only inside the branch that can actually return a hit. On the context-build path it then runs zero times; on genuine post-command reuse it still runs as before.
2. Stop writing unreachable cache entries for system tabs at `:990`/`:994` and stop seeding them in `open_app()` at `:696-708` (both are permanently excluded by `:965-966`). Keep the turn-boundary clear at `:1065` for #217 correctness; re-check the per-build clear at `:1132` only after observing whether any hits remain.
3. Observe, do not assert (agent.md rule 1): instrument `_interface_render_key()` call count, run `python -m cli_service.server -s` plus `tests/sim_observe.py`, and confirm the rebuilt context is byte-identical while context-build key calls drop to ~0. Specifically replay the #217 `[context, edit_note]` batch and confirm the `edit_note` refresh still shows the new note body.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.
