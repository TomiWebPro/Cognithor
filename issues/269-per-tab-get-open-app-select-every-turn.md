# [P2] refresh_interface re-queries the DB for every tab even when the caller already loaded the record

- Status: done
- Area: waste
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `core/app/app_manager.py:1125-1126` — `get_agent_context()` loads the whole tab set once into `records`, then passes that same list to `refresh_interfaces(agent_id, records=records)`
  - `core/app/app_manager.py:1004-1017` — `refresh_interfaces()` loops the passed records but calls `self.refresh_interface(rec.id, agent_id=agent_id)`, discarding `rec`
  - `core/app/app_manager.py:953-956` — `refresh_interface()` starts with `record = self.get_open_app(tab_id, agent_id=agent_id)`
  - `core/app/app_manager.py:794-812` — `get_open_app()` issues `SELECT * FROM agent_open_apps WHERE id = ? AND agent_id = ?`
  - `core/app/app_manager.py:944-951` — `process_tab_operations()` calls `refresh_interface()` directly for updated tabs (same re-fetch on the execute path)
  - Contrast: done #026 removed a second full `list_open_apps()` scan and done #036 consolidated the number of refresh passes; neither touches this per-record SELECT. Done #018 caches `generate_interface()` renders and done #064 skips no-op UPDATEs — both operate *after* the SELECT.

## Problem

The per-turn context path deliberately loads tabs once to avoid repeated scans
(`app_manager.py:1122-1126`), but the very next call throws that work away:

```python
# core/app/app_manager.py:1013-1017
targets = records if records is not None else self.list_open_apps(agent_id)
for rec in targets:
    iface = self.refresh_interface(rec.id, agent_id=agent_id)   # rec is discarded
    if iface is not None:
        rec.interface_text = iface

# core/app/app_manager.py:953-954
def refresh_interface(self, tab_id: str, agent_id: Optional[str] = None) -> Optional[str]:
    record = self.get_open_app(tab_id, agent_id=agent_id)       # SELECT * per tab
```

`get_open_app()` runs `SELECT * FROM agent_open_apps WHERE id = ? AND agent_id = ?`
(`:806-809`) for **each** tab. With N open tabs, `get_agent_context()` therefore
issues N extra point queries per turn on top of the single `list_open_apps()` that
already returned every field those queries re-fetch. The `list_open_apps()` result
(`AgentOpenAppRecord`) has exactly the shape `refresh_interface()` needs — `id`,
`app_id`, `tab_label`, `params`, `is_persistent`, `interface_text`.

This is pure overhead, not a behavior dependency: `refresh_interface()` only uses
`record` for the render key, app/registry lookup, params, persistence flag and the
no-op-UPDATE comparison. `#018`'s cache can skip the render and `#064`'s guard can
skip the write, but neither can skip this read, so it runs even on completely idle
turns. Tab count is already unbounded (open #259), so the cost scales with the
agent's tab world.

## Why it matters (vision link)

`VISION.md:24-25` — context is rebuilt every turn, so every wasted operation in
the harness is paid on **every** turn; bloat is the enemy. `VISION.md:33` names
waste in `generate_interface()` and duplicate work as an auditor lens. This is a
constant-per-tab DB read on the hottest path in the harness, and it is strictly
redundant with a query made two lines earlier in the same function.

## Suggested fix

Core-local, no app-dir changes (fix dept):

1. Add an optional `record: Optional[AgentOpenAppRecord] = None` parameter to
   `refresh_interface()`; when supplied, use it directly and skip `get_open_app()`.
   Keep the existing `record is None` path untouched for direct callers
   (`process_tab_operations()`, `_do_open_app` refreshes, the runner/simulator
   note branches) so their ownership scoping is unchanged.
2. In `refresh_interfaces()`, pass `record=rec`. The ownership check is preserved
   because `records` already came from `list_open_apps(agent_id)`, which scopes by
   agent. Verify that a stale record cannot be used after a tab is closed
   mid-pass (fall back to the query if `get_open_app()` would return `None`, or
   keep the failure path bounded).
3. Optionally do the same for `process_tab_operations()` at `:944-951`, where the
   tab record is already in scope.
4. Observe with `python -m cli_service.server -s`: open several tabs, advance
   several idle turns, and READ the rebuilt context. Rendered text, CW counts,
   note lifetimes and past actions must be byte-identical; only the per-tab SELECT
   count drops. Run `tests/sim_observe.py` and read the full output. Do not claim
   #026/#036 as proof — confirm the SELECT inside `refresh_interface()` itself.

## Builder notes
Batch-G (2fd2b86, merged 7fe86bc): fix + flipped/passing baseline or new regression test; targeted 74 passed + sim_observe green.
