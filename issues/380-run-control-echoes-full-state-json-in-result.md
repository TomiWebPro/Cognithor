# [P2] run_control echoes the full capped state_json into every labeled execute result

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-app-audit-b (relay node B)
- App/core paths:
  - `apps/run_control/handler.py:141-150` (`_result` sets `state_json` on every result)
  - `apps/run_control/handler.py:139-140` (`_state_str` caps at 20,000 chars ≈ 5,971 `cl100k_base` tokens)
  - `apps/run_control/handler.py:675-678` — the same state string is already written into the tab's `params.state_json`, so the top-level result copy is a duplicate
  - `apps/run_control/handler.py:626-636` — `_state_from` path: tab state is read back and a caller-passed `state_json` wins, so the tab is authoritative
  - `apps/run_control/manifest.py:67` — `state_json` is documented only as the offline handoff field

## Problem
Every execute result carries the full capped `state_json`, even for a labeled
tab whose params already hold the identical string:

```python
# apps/run_control/handler.py:141-146
result = {'success': ok, 'mode': mode, ..., 'state_json':
          _state_str(state) if state is not None else ''}

# apps/run_control/handler.py:672-678
def execute(self, params):
    tab_label = p.get('_tab_label') or p.get('tab_label')
    result = execute_run_control(p, self)
    if tab_label and result.get('success'):
        stored = {k: v for k, v in result.items()
                  if not k.startswith('_') and k != 'state_json'}
        result['_update_tabs'] = [{'app_id': _APP_ID, 'tab_label': tab_label,
            'params': {'result': stored,
                       'state_json': result.get('state_json', ''), ...}}]
```

Measured with `cl100k_base` (the scanner's encoder,
`scripts/app_audit.py:80-85`) on real handler calls with isolated state
(`state_json='{}'` seeds, no module-global contamination):

| Scenario | Labeled result | Top-level `state_json` inside it |
|---|---:|---:|
| trace start | 184 tok | 61 tok (174 chars) |
| trace report, 8 steps | 1,368 tok | **394 tok** (1,633 chars) |
| budget, 10 charges | 863 tok | 278 tok (731 chars) |
| safety audit, 5 steps | 1,137 tok | 278 tok (1,076 chars) |
| 20,000-char cap | — | **~5,971 tok** |

For a labeled tab the state is persisted into tab params at `:678` and read
back at `:626-636`, so the returned top-level copy is pure duplication on every
execute. A 5–10 step composed run that consults this app repeatedly pays it
five to ten times. A blanket removal would break the tab-less/offline
transplant path, which does need the field, so the fix must be conditional.

## Why it matters (vision link)
`VISION.md:3-4` / `agent.md:21`: "State is tabs, not transcript … render live
state in `generate_interface()`." `audits/PLAN.md` Phase 1 #1 defines the rule:
`result.pop("state_json"/...)` when `tab_label` is set, keep it for tab-less /
offline calls. That pass fixed only `diagnose`, `research_loop` and
`change_brief`; open #367 (`api_diff`), #376 (`recipe_book`) and #378
(`repo_map`) are the same miss on other apps, and `run_control` is another —
and it is named explicitly in PLAN Phase 1 #1. This is measured per-execute
waste (up to ~6k tok), not a style nit.

## Suggested fix
In `RunControlHandler.execute` (`apps/run_control/handler.py:672-679`), read
`tab_label` as it already does, then after `execute_run_control` add:

```python
if tab_label and result.get('success'):
    result.pop('state_json', None)   # tab params already carry it (:678)
```

Keep `_update_tabs.params.state_json` at `:678` unchanged so the tab stays
authoritative and `:626-636` still transplants. Emitting nothing on a failed
labeled execute is already the current behavior (the `_update_tabs` guard is
`success`), so popping only inside that branch preserves the failure shape;
tab-less / offline callers keep the field. Expected: -61..-394 tok per execute
typical, up to ~-5,971 at the cap; no interface, manifest or core change.
Verify by executing `budget define` on an open labeled tab (execute result has
no `state_json`, tab params still do) and by a tab-less execute (field still
present). Run `python3 -m pytest tests/test_apps_run_control.py -q`.

## Builder notes
pop state_json from labeled-tab result (captured before pop so tab params keep it). batch-e1 65668e6.

