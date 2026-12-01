# [P2] handoff_card echoes full cards_state into every execute result despite authoritative tab

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-app-audit-b (relay node B)
- App/core paths:
  - `apps/handoff_card/handler.py:187-204` — `done()` always includes `"cards_state": state` on success and failure
  - `apps/handoff_card/handler.py:394-407` — the same state is written into the labeled tab's `params.cards_state`; `stored` explicitly excludes the key
  - `apps/handoff_card/handler.py:347-360` — state is read back from that tab when no explicit `cards_state` is passed, so the tab is authoritative
  - `apps/handoff_card/manifest.py:71-77,117` — `cards_state` is documented as the offline handoff field
  - `audits/PLAN.md:71-76` — Phase 1 rule: `result.pop(<state key>)` when `tab_label` is set, keep it for tab-less callers

## Problem
Every execute result re-prints the full card state, even for a labeled tab whose
params already hold the identical state and whose interface already previews it.
Measured with `cl100k_base` (the scanner's encoder, `scripts/app_audit.py:80-85`)
on real `execute_handoff_card` calls:

| Scenario | Result | `cards_state` inside it |
|---|---:|---:|
| capture 1 card (`status`, `path`) | 111 tok | 17 tok |
| bind 1 card | 122 tok | 17 tok |
| 10 cards × 5 fields × 300 chars (documented caps) | 4,620 tok | **2,240 tok (48%)** |
| 10 cards × 16 fields × 300 chars | 14,300 tok | **7,080 tok** |

The tab write at `:399-407` stores `cards_state` separately and strips it from
`stored`, so the top-level copy is pure duplication for a labeled execute. A
5–10 step composed pipeline that consults this app at each step pays it that
many times. A blanket removal would break the tab-less/offline handoff, which
does need the field, so the fix must be conditional. This is the same miss as
open #367 (`api_diff`), #376 (`recipe_book`), #378 (`repo_map`), #380
(`run_control`) and #386 (`answer`); `handoff_card` was not in the Phase 1
named list and has no issue filed against it. Measured per-execute waste, not a
style nit.

## Why it matters (vision link)
`VISION.md:3-4` / `agent.md:21`: "State is tabs, not transcript … render live
state in `generate_interface()`." `audits/PLAN.md:71-76` sets the rule
`result.pop(<state key>)` when `tab_label` is set, with no interface change and
no new prose. Up to ~7,080 tok of an execute result is duplicate state the tab
already serves.

## Suggested fix
In `HandoffCardHandler.execute` (`apps/handoff_card/handler.py:379-408`), keep
the `_update_tabs` block at `:394-407` untouched and, inside its success guard,
drop the echo before returning:

```python
if tab_label and result.get('success'):
    stored = {...}                       # existing :395-398
    result['_update_tabs'] = [...]       # existing :399-407
    result.pop('cards_state', None)      # tab params already carry it
```

Pop only on success: failed labeled executes emit no tab update, so their
`cards_state` still helps the agent recover; tab-less/offline callers keep the
field unchanged. Expected: -17 tok per execute typical, -2,240 tok at the
documented caps and -7,080 tok at absolute caps; no interface, manifest or core
change. Verify by driving capture→bind on an open labeled tab (result has no
`cards_state`, tab params still do) and by a tab-less execute (field still
present). Run `python3 -m pytest tests/test_apps_handoff_card.py -q`.

## Builder notes
pop cards_state from labeled-tab result (captured before pop). batch-e1 65668e6.

