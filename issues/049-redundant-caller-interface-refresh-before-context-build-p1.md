# [P1] Redundant full `refresh_interfaces` pass before `get_agent_context` in runner and simulator

- Status: done
- Area: waste
- Found: 2026-11-16 by cognithor-audit
- App/core paths:
  - `core/agent/runner.py:76-87` (calls `self.app_tab_mgr.refresh_interfaces(agent_id)` immediately before `get_agent_context(...)`)
  - `sim_agent_service/simulator.py:232-243` (calls `app_tab_mgr.refresh_interfaces(agent_id)` immediately before `_context(...)` / `get_agent_context(...)`)
  - `core/app/app_manager.py:545-618` (`get_agent_context` already performs `self.refresh_interfaces(agent_id)` during context assembly, plus additional note/context-window refresh work)

## Problem
Both production and simulator refresh every open tab, then immediately request a rebuilt context that refreshes tabs again:

```python
# core/agent/runner.py:76-77
self.app_tab_mgr.refresh_interfaces(agent_id)
ctx = self.app_tab_mgr.get_agent_context(...)

# sim_agent_service/simulator.py:232-233
app_tab_mgr.refresh_interfaces(agent_id)
ctx = _context(...)
```

`AppTabManager.get_agent_context` begins by ensuring/syncing tabs and then calls `self.refresh_interfaces(agent_id)` itself (`core/app/app_manager.py:552`), and may perform further targeted refreshes (e.g. notes/context-window handling) before returning. The caller-side pre-refresh therefore regenerates and persists interfaces for all tabs an extra time per turn/input with no new state changes in between.

## Why it matters (vision link)
`VISION.md`: "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." Full-tab refresh triggers handler `generate_interface` execution and DB writes across all open tabs; redundant passes add avoidable latency and I/O on every turn. `agent.md` also requires simulator/runner parity in observable turn handling — redundant work should be removed consistently in both paths. (Related to but distinct from `issues/036-redundant-interface-refresh-passes-per-turn-p1.md`, which focuses on redundant passes inside `get_agent_context`.)

## Suggested fix
Consolidate refresh responsibility so each turn does the minimum necessary work (one session):
1. Remove the caller-side `refresh_interfaces(agent_id)` pre-pass in `core/agent/runner.py:run` and `sim_agent_service/simulator.py` input/dispatch flow, relying on `get_agent_context` as the single context-build/refresh entry point (or alternatively make `get_agent_context` assume callers already refreshed — pick one contract and apply consistently in both).
2. Ensure semantics remain unchanged: commands that mutate state before context rebuild still result in up-to-date interfaces in the returned context; note expiry/sync and context-window token updates continue to behave correctly.
3. Manually observe via `python main.py -s` and compare with production runner behavior expectations: opening apps, executing handlers that update tabs, and note/diary/time interactions should show the same context after each step without the extra pre-refresh.

## Builder notes
Verified already fixed in code; no new code change required. The caller-side
`refresh_interfaces(agent_id)` pre-pass named in the issue is gone from both
paths: `core/agent/runner.py::run` now does `advance_turn(...)` then
`get_agent_context(...)` directly, and `sim_agent_service/simulator.py`
(`_handle_input` → `_context` → `get_agent_context`) has no pre-refresh.
`AppTabManager.get_agent_context()` (`core/app/app_manager.py:791`) is the
single refresh/context-build entry point (`self.refresh_interfaces(agent_id,
records=records)` after ensure/sync). The redundant pass was removed in the
checkpoint commit (f83f747, which replaced it with `advance_turn`); the issue
was filed against stale line refs. This mirrors prior "already fixed and
verified" fixes (#036, #021).

Observation (READ, not asserted): `python3 tests/sim_observe.py` exited 0
(1240 lines, no tracebacks). Read the full session: manifests OK; open →
execute → read context showed current interfaces after state changes
(list_directory/edit_file/fetch_url/memory_search tabs); protocol-loop parity
(#101 bare-key/shortcut/open-alias all simulator=runner=True); runner vs
simulator past-actions parity (#042 sim_rows=6 runner_rows=6
payload_keys_match=True); wait/wait_until and config context responses all
carry refreshed context. No duplicate pre-refresh surface observable; context
is rebuilt once per turn through `get_agent_context` in both paths.

Selection note: the three open P0s (088 fetch_url/net, 095 sqlite_query/fs,
099 python_sandbox/dev) all require edits inside dept-owned app dirs, which
the fix role must not touch, so I fell through to the oldest workable P1.

Commit: `fix: #049 redundant caller interface refresh already fixed and verified`
