# [P1] `run_control` keeps an unguarded agent-global `_STATE` fallback — a fresh labeled tab inherits another tab's run ledger

- Status: done
- Area: vision
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - `apps/run_control/handler.py:626-635` — state resolution; the defect is `if raw is None: raw = _STATE.get(agent_id, {})` at `:634-635`, which lacks the `and not p.get('_tab_label')` guard.
  - `apps/run_control/handler.py:640` — `_STATE[agent_id] = dict(state)`: the global bucket is keyed by agent only, not by tab label.
  - `apps/run_control/handler.py:101-115` — `_live_tabs()` returns each open tab's params; a fresh tab has no `state_json`, so the scan at `:629-633` leaves `raw` as `None`.
  - `apps/run_control/handler.py:672-678` — labeled executes echo the computed state into that tab's own `params.state_json`, so the borrowed state becomes authoritative in the tab.
  - `sim_agent_service/simulator.py:614` and `core/agent/runner.py:833` — both dispatch paths inject `_tab_label` into the action; neither merges persisted tab params into `execute`, so the bad branch is human-reachable.
  - `issues/515-run-compose-global-state-shadows-tab-state.md:11` — cites `apps/run_control/handler.py:626-636` as "the sibling app has the correct order"; that check covered precedence only and missed this guard.
  - `issues/530-ten-stateful-apps-fresh-labeled-tab-inherits-global-state.md:6-19,44-46` — same defect class, ten named apps; `run_control` is absent from both its affected list and its "correctly guarded" contrast list.

## Problem

`run_control` was converted to read state from its own labeled tab, but the last-resort global fallback is not guarded by `not tab_label`:

```python
# apps/run_control/handler.py:626-636
raw = p.get('state_json')
if raw in (None, ''):
    raw = None
    for tab in _live_tabs(getattr(handler, 'ctx', None), agent_id):
        if tab['app_id'] == _APP_ID and (not p.get('_tab_label') or tab['tab_label'] == p.get('_tab_label')):
            candidate = tab['params'].get('state_json')
            if candidate:
                raw = candidate; break
    if raw is None:                       # <-- missing "and not p.get('_tab_label')"
        raw = _STATE.get(agent_id, {})    # agent-scoped global -> another tab's ledger
```

Verified read-only on this checkout with a stub `ctx.list_open_tabs` exposing one fresh `run_control` tab labeled `B` (empty params) and `_STATE["demo"]` seeded from tab A:

```
execute_run_control({"mode":"trace","op":"list","agent_id":"demo","_tab_label":"B"})
  success: True  counts: {'runs': 1}
  rows: [{'run_id': 'FROM_TAB_A', 'status': 'running', 'steps': 0}]
  inherited A state: True
```

`RunControlHandler.execute()` then rewrites B's own tab params with `state_json = {"traces":{"FROM_TAB_A":...}}`, so the corruption persists in the authoritative tab and `generate_run_control_interface()` renders it as if it were B's own run ledger. A human driving `python -m cli_service.server -s` who builds a trace in tab A and opens a fresh tab B sees B report A's runs, with no visible cause in the tab world.

This is not a duplicate: #515 scopes the same defect class to `run_compose` only and explicitly calls `run_control` correct; #530 enumerates exactly ten *other* converted apps and prescribes the missing guard, but never names `run_control`. Neither issue would be fixed by touching this fallback.

## Why it matters (vision link)

VISION.md:3-4 — "An agent's whole world is its open tabs; every turn the world is rebuilt from `generate_interface()`." VISION.md:22-23 requires a human to step into the agent's shoes via the simulator; VISION.md:35-36 lists "anything a human can't observe via the simulator" as a vision break. agent.md:20 — "State is tabs, not transcript." With a hidden per-agent global overriding an un-echoed tab, tab state is no longer authoritative and the simulator cannot reproduce the agent's verdict. The fix stays inside the app, honoring VISION.md:12-15 (extension-only growth).

## Suggested fix

App-local, zero core edits (follow `apps/answer/handler.py:862-867` and `apps/diagnose/handler.py:958-959`):

1. At `apps/run_control/handler.py:634`, change the guard to `if raw is None and not p.get('_tab_label'):`, with a comment that a real labeled tab that never echoed `state_json` must read as EMPTY, not inherit another tab's agent-scoped global.
2. Keep `_STATE` as a tab-less / offline fallback and keep the `_update_tabs` echo at `:677-678` unchanged.
3. Verify by observation, not assertion (agent.md:27-42): in `python -m cli_service.server -s`, open two labeled `run_control` tabs with different traces, execute `trace:list` on each, and read both interfaces with your own eyes — a fresh tab B must list no runs, and clearing `_STATE` must not change tab A's verdict. Run `python3 tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.

