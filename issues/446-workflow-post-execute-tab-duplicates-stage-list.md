# [P2] workflow post-execute tab duplicates the stage list and Recipe line every turn

- Status: done
- Area: waste
- Found: 2026-11-27 by cognithor-audit (relay node B)
- App/core paths: `apps/workflow/handler.py:258,266-284` (`generate_workflow_interface`), `apps/workflow/handler.py:324-333` (state write-back)

## Problem
`generate_workflow_interface()` renders the same information twice in the
post-execute tab, and that tab is rebuilt on **every turn** while open:

1. `request_lines` prints `Recipe: ...` (line 258) and `success_lines` prints
   it again (line 268).
2. `success_lines` emits a `Stages:` block with one line per stage (lines
   270-273), then immediately emits the `plan` (lines 279-283), whose first
   lines are the *same* `N. app_id  (tab_label)` rows for every stage and
   rejection.

Measured on a 4-stage builtin recipe (tiktoken cl100k_base, real handler):
post-execute tab = 236 tok; the duplicate `Recipe` line = 8 tok and the
duplicated `Stages:` block (4 stages) = 52 tok, i.e. **~60 tok/turn of pure
duplication** (~25% of that tab). The empty tab is only 41 tok, so execution
nearly sextuples the per-turn cost and a quarter of the increase is redundant.

Observed post-execute tab (duplicated lines marked `DUP`):
```
  Recipe: search_read_edit_test            <- from request_lines (258)
  ...
  Recipe: search_read_edit_test   (DUP)    <- from success_lines (268)
  Tabs opened: 4
  Stages:                          (DUP)
    1. file_search  (1 · Search)   (DUP)
    2. read_from_file  (2 · Read)  (DUP)
    3. edit_file  (3 · Edit)       (DUP)
    4. terminal  (4 · Test)        (DUP)

  1. file_search  (1 · Search)              <- plan, identical rows
       query: ...
  ...
```

## Why it matters (vision link)
PLAN.md "Adding prompt prose to interfaces: mostly yes, a waste. Every line in
`generate_interface()` is paid on every turn." This is the clearest kind of
per-turn waste: identical tokens emitted by one handler, not a design tradeoff
or a missing hint. `issues/` already tracks cross-app tab-replay (#376/#378/
#427/etc.) and shared helpers (#263/#327); none covers this app's internal
double-render of its own stage list.

## Suggested fix
In `apps/workflow/handler.py::generate_workflow_interface.success_lines`:
- Remove the duplicate `Recipe:` entry (line 268); `request_lines` already
  prints it in both empty and success states.
- When `plan` is non-empty, drop the `Stages:` header and its stage loop
  (lines 270-273) — the plan already lists every selected and rejected stage.
  If truncation at `plan.splitlines()[:14]` (line 282) could hide stages, keep
  a single compact count line instead of the full block.

App-shaped, no core change, no interface semantics lost. One smoke test
(`tests/test_apps_workflow.py`) should still pass; verify the post-execute tab
drops from ~236 to ~176 tok and every stage/rejection is still shown once.

## Builder notes
duplicate Recipe + stage loop removed when plan present. batch-e1 65668e6.
(leave empty; builder fills in what it did + commit)
