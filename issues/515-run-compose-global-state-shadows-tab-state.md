# [P1] `run_compose` reads the agent-global `_STATE` before the tab — a second labeled tab inherits another tab's state

- Status: done
- Area: vision
- Found: 2026-11-28 by cognithor-audit (run #issue-finder-2026-11-28)
- App/core paths:
  - `apps/run_compose/handler.py:757` — `state = _seed_state(p.get('state_json')) if p.get('state_json') else dict(_STATE.get(agent_id, _seed_state('')))` puts the process-global map **ahead** of the tab.
  - `apps/run_compose/handler.py:758-763` — the `_live_tabs` scan (the only place the tab is read) runs only when the global is empty (`if not any(state.values())`).
  - `apps/run_compose/handler.py:766` — `_STATE[agent_id] = dict(state)` — the map is keyed by **agent only**, not by tab label.
  - `apps/run_compose/handler.py:796-801` — labeled executes write `state_json` back into their own tab params, so the tab does carry authoritative state.
  - `apps/run_control/handler.py:626-636` — the sibling app has the correct order: explicit `state_json` → labeled tab → `_STATE` last.
  - `apps/answer/handler.py:858-867` — the converted app guards the global fallback with `if not state and not tab_label` and comments "Tab state is authoritative (issue #115)".
  - `core/agent/runner.py:821-833` and `sim_agent_service/simulator.py:648` — execute actions come from the model command and are **not** merged with tab params, so a normal `{"mode":"plan","op":"show"}` action has no `state_json` key.

## Problem

`run_compose` never received the tab-authority conversion that `run_control`, `answer` and the other stateful apps got. Its precedence is:

```python
# apps/run_compose/handler.py:757-763
state = _seed_state(p.get('state_json')) if p.get('state_json') else dict(_STATE.get(agent_id, _seed_state('')))
if not any(state.values()):
    for tab in _live_tabs(getattr(handler, 'ctx', None), agent_id):
        if tab['app_id'] == _APP_ID and (not p.get('_tab_label') or tab['tab_label'] == p.get('_tab_label')):
            seed = tab['params'].get('state_json') or tab['params'].get('result')
            if seed:
                state = _seed_state(seed); break
```

Since the global is populated by *every* execute (`:766`) and keyed only by `agent_id`, a tab whose own params contain state is ignored whenever another tab has written the global first. Verified at runtime on this checkout with a stub `ctx` exposing `list_open_tabs`:

```
tab PLAN-A params.state_json = {"current":"FROM_TAB","board":{"title":"TAB"}}
_STATE["verify-agent-2"]     = {"current":"FROM_GLOBAL","board":{"title":"GLOBAL"}}
execute_run_compose({"mode":"plan","op":"show","agent_id":"verify-agent-2","_tab_label":"PLAN-A"}, handler)
  -> result["state_json"] = {"current":"FROM_GLOBAL","board":{"title":"GLOBAL","tasks":[]}}
     contains FROM_TAB: False
```

Concrete consequences for a human in the simulator: open tab A, build a plan, then open a fresh tab B and execute it — B silently starts with A's plan instead of empty state. Two open `run_compose` tabs share one bucket and the first writer wins; editing/reopening a tab's `state_json` has no effect while the global is non-empty. The saved tab interface still renders whatever B echoed, so the divergence is not visible until the next execute produces a verdict from the wrong board.

## Why it matters (vision link)

`VISION.md:3-4` — "An agent's whole world is its open tabs; every turn the world is rebuilt from `generate_interface()`." `agent.md:20` — "State is tabs, not transcript." `VISION.md:22-23` requires a human to be able to step into the agent's shoes via the simulator; a per-agent hidden global that overrides the tab makes the outcome unreproducible by observing the tab world. `VISION.md:35` lists "anything a human can't observe via the simulator" as a vision break.

## Suggested fix

App-local only; no `core/`, `api_service/` or `apps/_lib/` edit.

1. Reorder `apps/run_compose/handler.py:757-766` to match `apps/run_control/handler.py:626-636`: use an explicit `state_json` action param first; otherwise scan `_live_tabs` for a row with the matching `app_id` **and** `_tab_label`; use `_STATE.get(agent_id)` only if neither source exists.
2. Guard the global fallback with `not tab_label` exactly as `apps/answer/handler.py:866` does, so a labeled tab that never echoed state reads as EMPTY rather than inheriting another tab's registry.
3. Keep the `_STATE` write at `:766` for tab-less callers only. Do not change the `_update_tabs` shape at `:800` in this issue (the duplicate `state_json` copies are #501).
4. Verify by observation, not assertion (`agent.md:27-42`): in `python -m cli_service.server -s`, open two labeled `run_compose` tabs with different boards and execute `show` on each; read both interfaces with your own eyes and confirm each reflects only its own tab. Run `python3 tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.

