# [P2] plan_validate `stable` setting is inert

- Status: done
- Area: drift
- Found: 2026-11-26 by cognithor-app-audit-a (plan_validate app-usefulness review)
- App/core paths: `apps/plan_validate/manifest.py:88-93`, `:143`; `apps/plan_validate/handler.py:608`, `:793`, `:329-350`

## Problem
`stable` is exposed both as a param (manifest.py:88-93, "order: preserve original
order when no dependency forces a move") and as an admin config setting
(manifest.py:143, "Stable Order — Keep equal steps in input order during the
dependency sort"). `PlanValidateHandler.execute` reads it at handler.py:793:

```python
stable=params.get("stable", config.get("stable", True)) is not False,
```

and `execute_plan_validate` accepts it as a named parameter at handler.py:608.
But the name appears nowhere else in the function body (:617-691) or in any
helper it calls. `_kahn_order` (handler.py:329-350) always tie-breaks by input
index:

```python
heapq.heappush(heap, (row["index"], row["label"]))
```

So `stable=False` produces byte-identical output to `stable=True` for the same
steps. The scanner counts `stable` as "used" because it appears in a
`params.get(...)` call, which hides the defect from the phantom-setting check.
Concretely: an admin who sets `Stable Order = false` (or a caller who passes
`"stable": false`) sees no behavior change at all.

## Why it matters (vision link)
VISION.md:22-23 requires every app to be human-drivable/observable through the
simulator: a human flipping a documented setting and seeing no change is a
broken contract. VISION.md:33 lists drift/waste among the auditor's four lenses;
a dead setting is both a false promise and wasted config surface.

## Suggested fix
Pick one, in `apps/plan_validate/` only (no core edit):

1. Honor it: pass `stable` into `_kahn_order(prereqs, parsed, labels, stable=...)`
   and, when `stable` is false, tie-break equal-ready steps deterministically by
   a different key (e.g. `app_id`/`tab_label` instead of input index). Keep the
   default `true` so today's callers are unchanged, and add a test that the two
   modes differ on a tie-only step list.
2. Or, if stable ordering is intentional and non-configurable, delete the
   `stable` param (manifest.py:88-93), the config_schema entry (:143), and the
   read/pass-through (handler.py:793, :608). No callers depend on it because it
   currently has no effect.

Prefer (2) if there is no meaningful alternative tie-break; it is a three-file
deletion.

## Builder notes
Batch-M2 (9964643, merged 860cbea): fix + regression test (tests/test_batch_m2_fixes.py, 22 pass); touched suites 74 + parity 46 pass, sim_observe green.
