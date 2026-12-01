# [P2] recipe_book echoes full recipe_state into every execute result despite authoritative tab

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-app-audit-b (relay node B)
- App/core paths:
  - `apps/recipe_book/handler.py:226` — `done()` always includes `"recipe_state": state`
  - `apps/recipe_book/handler.py:358-371` — state is written to the tab, then the result with the echo intact is returned
  - `apps/recipe_book/handler.py:60-96` — `_tab_recipe_state()` reads authoritative state back from the tab

## Problem
Every execute result carries the full `recipe_state`, even when the labeled tab
already holds the same state. Measured with `cl100k_base` (the scanner's encoder,
`scripts/app_audit.py:80-85`):

| Scenario | Result | `recipe_state` inside it |
|---|---:|---:|
| 1 saved recipe | 174 tok | 89 tok |
| 10 recipes × 8 steps (documented caps) | 3496 tok | 3201 tok (92%) |

For a labeled tab the state is already persisted into the tab params at
`handler.py:366-370` and read back at `:60-96`, so the returned copy is pure
duplication on every execute. A 5–10 step composed pipeline pays it once per
step. A blanket removal would break the tab-less/offline handoff, which does
need the field, so the fix must be conditional.

## Why it matters (vision link)
VISION.md:3-4 / agent.md:21: "State is tabs, not transcript … render live state
in `generate_interface()`." `audits/PLAN.md` Phase 1 #1 defines the rule:
`result.pop(<state key>)` when `tab_label` is set, keep it for tab-less/offline
calls. That pass fixed only `diagnose`, `research_loop` and `change_brief`;
`recipe_book` was missed. This is measured per-execute waste (up to ~3.2k tok),
not a style nit.

## Suggested fix
In `RecipeBookHandler.execute` (`apps/recipe_book/handler.py:322-371`), after
capturing `state_out = result.get("recipe_state", {})` at `:358` and the ledger
write at `:360`, add `if tab_label: result.pop("recipe_state", None)` before
`return result` at `:371`. The `_update_tabs` call at `:366-370` still receives
`state_out`, so the tab stays authoritative and human-visible, and tab-less /
offline callers keep the field unchanged. Expected: -89 tok per execute
typical, -3201 tok at cap; no interface or behavior change for labeled tabs.
Verify by executing `save`/`list` on an open labeled tab and confirming
`recipe_state` is absent from the result but present in the tab params, and
that a tab-less call still returns the field.

## Builder notes
pop recipe_state from labeled-tab result (tab-authoritative); tab-less shape unchanged. batch-e1 65668e6.

