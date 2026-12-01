# [P1] `_update_tabs` silently drops updates when no target tab is open; 71 apps still report success and `__past_actions__` erases the cause

- Status: done
- Area: vision
- Found: 2026-11-28 by cognithor-audit (issue-finder)
- App/core paths:
  - `core/app/app_manager.py:947-955` — `process_tab_operations()` `_update_tabs` loop: resolves target via `_find_tab_by_app_and_label()` and only writes `if existing is not None`; **no `else`, no warning, no error result**
  - `core/app/app_manager.py:1310-1314` — lookup returns `None` on zero matches (and first match on duplicates)
  - `apps/_lib/output.py:67-69` — `compact_for_past_action()` deliberately drops `_update_tabs` (and `_open_tabs`) from the past-action record
  - `core/agent/runner.py:903,919-924` and `sim_agent_service/simulator.py:671,689-690` — **both** dispatch paths funnel through `process_tab_operations()` and then record the compacted result; the simulator surfaces the success `result` *before* applying tab ops (`:671` before `:672`)
  - `apps/app_requirement_explaination.md:141-157` — documents `_update_tabs` as a side effect that "works in both the simulator and the production runner"; its example targets `app_id: "notes"`, which is not a real app id (the system tab is `__notes__`), so the documented example is itself an inert no-op
  - 71 of 74 app handlers emit `_update_tabs` (`grep -rl '"_update_tabs"' apps/*/handler.py`)
  - Non-duplication: open #476 covers the *opposite* case (two matching tabs → first wins) and explicitly asks to keep lookup semantics unchanged; open #260 covers forged `agent_id`/`_app_config` keys and malformed `params` inside this loop; done #115/#240 cover global-vs-tab state and corrupt JSON. None names zero-match silent discard or the erased cause line.

## Problem

The shared tab-mutation funnel treats "target tab not open" as a no-op:

```python
# core/app/app_manager.py:947-955
for tab_spec in result.get("_update_tabs", []):
    existing = self._find_tab_by_app_and_label(
        agent_id, tab_spec.get("app_id", ""), tab_spec.get("tab_label"))
    if existing is not None:
        self.update_tab_params(existing.id, tab_spec.get("params", {}), agent_id=agent_id)
        self.refresh_interface(existing.id, agent_id=agent_id)
    # zero matches -> nothing happens, nothing is logged, nothing returned
```

A concrete sequence in the simulator:

1. Open a labeled tab for a stateful app (e.g. `code_gate`, label `Gate`) and execute it — state is echoed into the tab.
2. Close that tab (a human is allowed to; `close_tab` is a first-class command). The app's canonical state now exists only in its process-global cache, because #115 made tab params authoritative on the read path.
3. Execute the app again with the same `tab_label`. The runner stamps `_tab_label` into the action without checking that the tab is open (`core/agent/runner.py:831-833`; simulator `:612-614`), the handler returns `success=True` with a fully populated state blob in the result, and `process_tab_operations()` finds no tab and silently discards the write.
4. The human sees a successful execute result with a full state payload (`simulator.py:671`), then a rebuilt context (`:697`) in which **nothing changed**. The next execute reads an empty/stale state from the tab, silently reverting the work.

The audit tier hides the cause. Both paths call `compact_for_past_action(result)` (`runner.py:920-921`, `simulator.py:689-690`), which keeps `success`, `app_id` and a short summary but explicitly strips `_update_tabs` (`apps/_lib/output.py:67-69`). `__past_actions__` therefore records "app A succeeded" — never which tab was supposed to be rewritten or what params were written. A human stepping through the simulator cannot tell whether a tab update landed, was dropped, or went to a different tab.

A second, related consequence: `process_tab_operations()` never receives the executing app's id, so a handler can name any other tab of the same agent in `tab_spec["app_id"]` and rewrite it (cross-app is not ownership-checked; cross-agent *is* checked at `app_manager.py:1322-1328`). The canonical documentation example (`app_requirement_explaination.md:154`, `app_id: "notes"`) relies on this and therefore does nothing — a reader copying the documented primitive gets silent state loss.

## Why it matters (vision link)

`VISION.md:3-4` — "An agent's whole world is its open tabs; every turn the world is rebuilt from `generate_interface()`" — fails when the world fails to change but the agent reports success. `VISION.md:22-23` — "a human must always be able to step into the agent's shoes" — fails because the dropped write and its cause are invisible in the simulator: the success result is shown *before* tab ops run, and the past-action record strips the mutation. `VISION.md:35-36` names "anything a human can't observe via the simulator" as a vision break. `agent.md:38-42` makes the simulator the contract for `process_tab_operations`, so a silent drop in that shared funnel is a break on **both** dispatch paths at once. Core is unavoidable here: the funnel and lookup live in frozen `AppTabManager` (`VISION.md:12-15`).

## Suggested fix

Core + shared-output change (fix dept), one session; keep the single-match behavior byte-identical so #476 remains independent:

1. In the `_update_tabs` loop (`app_manager.py:947-955`), make a zero-match target observable. Prefer reject-and-report: add a warning with `agent_id`, `app_id` and `tab_label`, and surface a bounded `update_tabs_failed` entry in the execute result (e.g. `{"app_id": ..., "tab_label": ..., "reason": "no open tab"}`) so the human sees it in the simulator's result payload. Do **not** silently create a tab — that would change harness authority.
2. Pass the executing app's id into `process_tab_operations()` and reject a `tab_spec["app_id"]` that names a different app, so the documented cross-app example fails loudly instead of silently. Allow system-tab targets only through an explicit trusted path, not a bare string from a handler result.
3. In `compact_for_past_action()` (`apps/_lib/output.py:40-72`), stop erasing the cause entirely: emit a short bounded line when `_update_tabs` / `_open_tabs` were requested, e.g. `"_update_tabs": [{"app_id": ..., "tab_label": ..., "params_keys": [...]}]`, capped with `truncate_text(... max_chars=300)`. Never persist the full state blob.
4. Fix the documentation example (`apps/app_requirement_explaination.md:153-155`) to use a real target id, and show the failure case.
5. Observe, don't assert (agent.md rule 1): in `python -m cli_service.server -s`, open a labeled tab, close it, re-execute with that label, and read the rebuilt context and `__past_actions__`. The human must see a visible failure, an unchanged tab with an explanation, and a past-action line naming the attempted tab. Repeat with a cross-app target and with the normal single-match path (which must remain unchanged). Run `tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.
