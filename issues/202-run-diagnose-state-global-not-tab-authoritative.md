# [P2] `run_diagnose` keeps canonical state in a module global; its `state_json` tab echo is write-only

- Status: done
- Area: vision
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `apps/run_diagnose/handler.py:16` — `_STATE: dict = {}`
  - `apps/run_diagnose/handler.py:747-756` — state read from `_STATE.get(agent_id, {})` when no `state_json` param is supplied; written back to `_STATE[agent_id]`
  - `apps/run_diagnose/handler.py:799-802` — `state_json` echoed into the tab via `_update_tabs` but never read back
  - `core/agent/runner.py:644-653` and `sim_agent_service/simulator.py:553-565` — persisted tab params are not fed into `execute` (the reason #115 converted other apps)
  - Contrast: `apps/claim_audit/handler.py:114-130,818-880` and `apps/answer/handler.py:819-871` — read canonical state back from labeled tabs via `ctx.list_open_tabs()`

## Problem
`run_diagnose.execute_run_diagnose()` takes its canonical state from a process-global dict keyed by `agent_id`, and only *writes* a copy into the tab:

```python
# apps/run_diagnose/handler.py:747-756
raw = p.get('state_json')
state = _seed_state(raw)
if not (isinstance(raw, str) and raw.strip()):
    state.update(_STATE.get(agent_id, {}))     # canonical read: module global
...
_STATE[agent_id] = state                       # canonical write: module global
result['state_json'] = _jline(_cap(state, 400, result), 4000)
```

```python
# apps/run_diagnose/handler.py:799-802
result['_update_tabs'] = [{'app_id': _APP_ID, 'tab_label': tab_label,
                           'params': {'result': stored, 'state_json': ..., 'agent_id': agent_id}}]
```

There is no `list_open_tabs` / tab-state read anywhere in the file (`grep -c list_open_tabs apps/run_diagnose/handler.py` = 0). Because the harness never feeds persisted tab params back into `execute`, the echoed `state_json` is decorative: a human driving `python -m cli_service.server -s` sees state in the tab that the next execute silently ignores, and a process restart wipes it while the DB/tab still shows the old value. Two labeled `run_diagnose` tabs for one agent also share a single global state bucket instead of having their own.

This is the exact anti-pattern #115 fixed for `source_notebook`/`query_planner`/`recipe_book`/`data_join` and their successors. `run_diagnose` was never in #115's path list, and that issue's builder notes assert the surviving successor apps were converted — this one was missed. It is the only remaining `_STATE` holder with no tab read path (verified across the 17 `_STATE`-holding handlers).

## Why it matters (vision link)
`VISION.md:3-4`: "An agent's whole world is its open tabs; every turn the world is rebuilt from `generate_interface()`." `agent.md:20`: "State is tabs, not transcript … render live state in `generate_interface()`." `VISION.md:22-23` requires a human to step into the agent's shoes via the simulator; a tab whose state the next execute discards breaks that observability. `VISION.md:35`: "vision breaks: anything a human can't observe via the simulator."

## Suggested fix
App-shaped, no core edits (follow the #115 pattern already used by `claim_audit`/`answer`):
1. In `execute_run_diagnose`, resolve canonical state from the labeled tab's persisted params via the injected context's `ctx.list_open_tabs(agent_id, max_tabs=40)` — parse `state_json` (or a `_STATE_KEY`-style dict param) from the tab whose `tab_label` matches. Treat a tab that never echoed state as empty; do not inherit another tab's global state.
2. Keep the module `_STATE` only as a tab-less/offline fallback, as the other converted apps do; continue echoing state into `_update_tabs` so the tab remains the single source of truth.
3. Scope state to the tab label (not just `agent_id`) so two `run_diagnose` tabs stay independent.
4. Observe via `python -m cli_service.server -s` / `tests/sim_observe.py`: build state in a labeled tab, clear the module global (process-restart equivalent, DB untouched), run another execute and confirm the state is recovered from the tab and the second labeled tab starts empty.

## Builder notes
Fixed on `build/test` (app-shaped, no core edits). Added
`_tab_state(ctx, agent_id, tab_label)` in `apps/run_diagnose/handler.py`: it
reads canonical state from the matching labeled tab's persisted params via the
sanctioned `AppHandlerContext.list_open_tabs()` (#196), preferring the new
`diagnose_state` dict key and falling back to parsing `state_json`. A matching
tab that never echoed state is treated as empty — it does not inherit another
tab's module-global state. `execute_run_diagnose` now seeds state from that tab
when no explicit `state_json` is supplied; `_STATE` remains only the offline/
tab-less fallback, and `_update_tabs` now echoes the dict state alongside the
`state_json` string so the tab is the single source of truth.
Verified by observation through the simulator dispatch path (`/tmp/opencode/
obsrun/observe_202.py`): built state in tab `RD-A`, cleared `h._STATE` (process
restart equivalent) and the next shape diff recovered the recorded baseline
(`baseline_keys=1`, verdict `compatible`); a second tab `RD-B` whose global was
poisoned still started empty (`shape diff needs baseline and observed shapes`).
`python3 tests/sim_observe.py` exit 0 (all 8 run_diagnose lenses + chain clean);
`python3 -m pytest tests/test_core_command_set_parity.py
tests/test_apps_file_search.py tests/test_apps_run_diagnose.py -q` → 24 passed.
Commit: `fix: #202 run_diagnose reads canonical state from labeled tabs`.

