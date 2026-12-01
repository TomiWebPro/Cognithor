# [P1] run_diagnose `diagnose` conditions ignore the criterion target value

- Status: done
- Area: drift
- Found: 2026-11-26 by cognithor-app-audit-a (relay node A)
- App/core paths:
  - `apps/run_diagnose/handler.py:401-423` — `_cond_ok(cond, value)` compares
    against `c` (the condition name) and coerces `float(c)` instead of the
    criterion's target value
  - `apps/run_diagnose/handler.py:463` — `_mode_diagnose` reads `target =
    c.get('value')` but never passes it to `_cond_ok`
  - `apps/run_diagnose/handler.py:474` — only `sat = any(_cond_ok(cond, v) ...)`
    is called; `:478` echoes `target` into `rows.reason`, hiding the bug
  - `apps/run_diagnose/manifest.py:31` — documents criteria as
    `{id,condition?,field?,value?,met?}`

## Problem
`_cond_ok` treats the *condition name* as the comparison target:

```python
# apps/run_diagnose/handler.py:401-423
def _cond_ok(cond, value) -> bool:
    c = str(cond or 'exists').lower()
    ...
    if c == 'eq':
        return value == c          # compares to "eq", not to c['value']
    if c == 'ne':
        return value != c          # passes by accident whenever value != "ne"
    if c == 'contains':
        return str(c) in str(value)  # asks whether "contains" is in the value
    v, target = float(value), float(c)   # float("gt") raises ValueError
```

Measured on real `execute_run_diagnose` calls with one satisfied criterion and
one `status: ok` trace step carrying the field:

| Condition | Field value | Target | Expected | Actual verdict |
|---|---|---|---|---|
| `eq` | 5 | 5 | done | `needs_repair` (`satisfied: 0`) |
| `contains` | "hello world" | "hello" | done | `needs_repair` |
| `gt` | 5 | 3 | done | `needs_repair` |
| `lt` | 2 | 3 | done | `needs_repair` |
| `count_at_least` | [1,2,3] | 3 | done | `needs_repair` |
| `ne` | 5 | 9 | done | `done` (accidental: 5 != "ne") |
| `non_empty` | "x" | — | done | `done` |

Each wrong case also emits a spurious repair step, e.g.
`redo_queue: [{"step":"s1","reason":"c1:unsatisfied","criterion_ids":["c1"]}]`,
and rows show the correct `reason` (the target), so the verdict looks
trustworthy. Only `exists`, `non_empty` and the explicit `met` shortcut work.
Five of the seven implemented comparisons therefore report satisfied
criteria as unsatisfied and drive the agent to repair work that is already
done — a wrong turn, not a style nit.

## Why it matters (vision link)
`VISION.md` / `agent.md`: the agent must be able to trust tool verdicts, and a
human stepping through the simulator must see the same world. A tool that
returns `needs_repair` plus a redo queue for a satisfied criterion silently
redirects the agent's next several turns; `truncate`-style caps do not help
because the output is well-formed. `audits/README.md` calls out exactly this
failure mode ("hides state it needs → wrong turns"). This is an implementation
drift from the manifest's documented `condition`/`value` contract, not a new
feature request.

## Suggested fix
App-shaped, one file:
1. Change `_cond_ok` (`handler.py:401`) to
   `_cond_ok(cond, value, target)`; compare `eq`/`ne` against `target`,
   `contains` against `str(target)`, and `gt`/`lt`/`count_at_least` against a
   safely coerced `float(target)` (return `False` on `TypeError`/`ValueError`,
   as the existing `try` already does).
2. At `:474`, pass the `target` computed at `:463`:
   `sat = any(_cond_ok(cond, v, target) for v in vals)`.
3. Keep `:478`'s `reason` echo and all other modes byte-identical.
No interface prose, manifest or core change. Verify by observation with
`python -m cli_service.server -s`: one criterion per condition above, each
should return `verdict: done`, `counts.satisfied: 1` and an empty `redo_queue`;
also confirm the explicit `met` path still works. Run
`python3 -m pytest tests/test_apps_run_diagnose.py -q` (green before and after;
add a regression case for `eq` to the existing smoke test if the builder wants
one, but do not edit app/manifest files outside this fix).

## Builder notes
Batch-M2 (9964643, merged 860cbea): fix + regression test (tests/test_batch_m2_fixes.py, 22 pass); touched suites 74 + parity 46 pass, sim_observe green.
