# [P2] `data_profile` 8-set `rows_state` registry cap is a no-op — named sets grow unbounded

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-app-audit-a (app-usefulness audit)
- App/core paths:
  - `apps/data_profile/handler.py:318-320` — cap check only sets `truncated`, then stores the set unconditionally
  - `apps/data_profile/handler.py:270` (full `rows_state` echoed in every execute result), `:540-553` (persisted into tab params)
  - Contrast: open #371 is the same defect in `apps/data_join/handler.py:289-291`, but that app has a documented `max_sets` param/config; `data_profile`'s cap is a hardcoded `8` with no param at all. Open #302 covers projecting the state that *is* kept, not enforcing the cap on how much is kept.
  - `tests/test_apps_data_profile.py` — only 2-row smoke tests; no multi-set coverage.

## Problem

`op=load` is written to keep at most 8 named row-sets, but the guard does not
enforce it:

```python
# apps/data_profile/handler.py:318-320
if name not in state and len(state) >= 8:
    truncated = True
state[name] = rows
```

The check only raises a flag; the new set is always stored, so `len(state)` grows
without bound (one new name per `load`). Measured with pure stdlib against
`execute_data_profile`, loading ten sets:

```
load s0: held=1  truncated=False
...
load s7: held=8  truncated=False
load s8: held=9  truncated=True
load s9: held=10 truncated=True
```

The full registry is echoed into every execute result (`:270`) and persisted into
the tab's params (`:550`). Every loaded set holds up to 200 rows × 40 cols × 1000
chars per cell (`:228-233`), so the stored/echoed blob grows roughly linearly with
the number of loads while the rendered tab stays capped at 10 KB / 50 lines
(`:34, 493`). This is distinct from #302 (which asks for a bounded projection of
the state kept) and from #371 (different app, different hardcoded constant); it is
the cap-enforcement half of the same two-part problem.

## Why it matters (vision link)

VISION.md:24-25 — context is rebuilt every turn, so state persisted in params is
re-loaded and hashed repeatedly (VISION.md:32 "Lean and fast"). agent.md:21 —
"State is tabs, not transcript": a registry that grows past its own guard makes
the `truncated` signal misleading to the human observing via the simulator
(VISION.md:35-36). The fix is app-local, respecting VISION.md:12-15 (core frozen).

## Suggested fix

App-shaped; no core or `apps/_lib/` edits.

1. In `apps/data_profile/handler.py:318-320`, when `name not in state` and
   `len(state) >= 8`, evict the oldest entry before inserting (keep dict insertion
   order, e.g. `state.pop(next(iter(state)))`), so `len(state) <= 8` always holds.
   Keep `truncated = True` as the signal.
2. Do not change the result or interface shapes; #302 owns the separate
   projection work.
3. Observe with `python3 -c` calling `execute_data_profile(rows_state=state,
   op="load", name=..., rows_json=...)` ten times: confirm `len(rows_state) == 8`
   and `truncated is True` from the ninth load on; then drive the same sequence in
   `python main.py -s` and read the rebuilt tab to confirm it stays ≤10 KB and
   shows the same column summary.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.
