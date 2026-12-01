# [P2] edit_plan echoes the full steps_state registry into every labeled execute result

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-app-audit-b (relay node B)
- App/core paths:
  - `apps/edit_plan/handler.py:507` — `result["steps_state"] = registry` on every result
  - `apps/edit_plan/handler.py:579-591` — the same registry is written into the labeled tab's `params.steps_state`, while `stored` at `:581-582` explicitly strips it
  - `apps/edit_plan/handler.py:147-180` — the registry is read back from that tab via `ctx.list_open_tabs()`, so the tab is authoritative
  - `apps/edit_plan/manifest.py:23` — `steps_state` is documented only as the offline seed/transplant param
  - `audits/apps/_dossiers/edit_plan.md:58` — scanner `state_echo: result carries state keys: steps_state`
  - `audits/PLAN.md:71-76` — Phase 1 rule: pop the state key when `tab_label` is set, keep it for tab-less callers

## Problem
Every labeled execute result re-prints the complete step registry, even though
the tab already holds it and the result's own `steps` field already holds the
same rows:

```python
# apps/edit_plan/handler.py:487-508, 579-591
result = {..., "steps": steps, ..., "steps_state": registry}   # :495, :507
...
if tab_label and result.get("success"):
    stored = {k: v for k, v in result.items()
              if not k.startswith("_") and k != "steps_state"}  # :581-582
    result["_update_tabs"] = [{... "params": {
        "result": stored,
        "steps_state": result.get("steps_state"),              # :588
        "agent_id": ...}}]
return result                                                   # steps_state still present
```

Measured with `cl100k_base` (the scanner's encoder,
`scripts/app_audit.py:80-85`) on real `execute_edit_plan` calls:

| Scenario | Full result | `steps_state` inside it |
|---|---:|---:|
| 5 steps (definition + 1 ref + 1 test + verify) | 975 tok (3,634 chars) | **418 tok (43%)** |
| 40 steps (35 refs / 5 tests / 5 importers) | 6,824 tok (22,344 chars) | **3,280 tok (48%)** |

Direct check of `EditPlanHandler.execute` with `_tab_label="plan"` confirmed the
returned result contains `steps_state`, the tab params contain it, and the
stored result does not. A composed coding loop consults this plan on every step
(`complete`, `reorder`, `get`), so the duplicate is paid repeatedly. Past actions
are compacted (`core/agent/runner.py:920-924`), so the waste is in the immediate
execute result, not the stored transcript. A blanket removal would break the
tab-less/offline transplant path, which does need the field, so the fix must be
conditional. This is the same miss as open #367 (`api_diff`), #376
(`recipe_book`), #378 (`repo_map`), #380 (`run_control`), #386 (`answer`) and
#392 (`handoff_card`); `edit_plan` had no issue filed against it.

## Why it matters (vision link)
`VISION.md:3-4` / `agent.md:21`: "State is tabs, not transcript … render live
state in `generate_interface()`." `audits/PLAN.md:71-76` sets the rule
`result.pop(<state key>)` when `tab_label` is set. Up to ~3,280 tok — nearly half
of a capped result — is duplicate state the tab and the `steps` field already
serve.

## Suggested fix
In `EditPlanHandler.execute` (`apps/edit_plan/handler.py:579-592`), leave the
`_update_tabs` block intact, including the `params.steps_state` assignment at
`:588`, and add one line inside the success guard:

```python
if tab_label and result.get('success'):
    stored = {...}                        # existing :581-582
    result['_update_tabs'] = [...]        # existing :583-591
    result.pop('steps_state', None)       # tab params already carry it
```

Keep the field on failure (no tab update is emitted then, so the agent can still
recover) and for tab-less/offline callers. Expected: −418 tok per typical
execute, −3,280 tok at the 40-step cap; no interface, manifest, core or test
change. Verify by driving `build` on an open labeled tab (result has no
`steps_state`, tab params still do, next `complete` still reads the registry)
and by a tab-less `build` (field still present). Run
`python3 -m pytest tests/test_apps_edit_plan.py -q`.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.
