# [P2] `data_join` `max_sets` is a no-op — held row-sets grow past the documented cap

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-app-audit-b (run #app-audit-b-2026-11-26)
- App/core paths:
  - `apps/data_join/handler.py:289-291` — cap check only flags `truncated`, then adds the set unconditionally
  - `apps/data_join/handler.py:221` (`_clamp_int` to 1..20), `:276` (`sets_state` echo), `:490` (tab persistence)
  - `apps/data_join/manifest.py:54` (param "Max named row-sets held (hard cap 20)"), `:74` (same in `config_schema`)

## Problem

`op=load` is supposed to keep at most `max_sets` named row-sets. It does not:

```python
# apps/data_join/handler.py:289-291
if name not in state and len(state) >= max_sets:
    truncated = True
state[name] = parsed[:max_rows]
```

The check only sets a flag; the new set is always stored, so `len(state)` can
exceed `max_sets` indefinitely (one new name per `load`). Measured with pure
stdlib against `execute_data_join`, asking for `max_sets=2` and loading five sets:

```
after load s0: held=1 truncated=False names=['s0']
after load s1: held=2 truncated=False names=['s0', 's1']
after load s2: held=3 truncated=True  names=['s0', 's1', 's2']
after load s3: held=4 truncated=True  names=['s0', 's1', 's2', 's3']
after load s4: held=5 truncated=True  names=['s0', 's1', 's2', 's3', 's4']
```

Both the `max_sets` model param and the admin `config_schema` entry are therefore
inert. The consequence is unbounded growth of the full `sets_state` echoed in every
execute result (`handler.py:276`) and persisted into the tab's params (`:490`),
which open #302 already identifies as re-loaded and hashed on every context rebuild.
This issue is distinct from #302: that one asks for a bounded projection of the
state that *is* kept; this one is that the documented cap on how much is kept is
never applied at all.

## Why it matters (vision link)

VISION.md:24-25 — context is rebuilt every turn, so unbounded state persisted in
params is paid repeatedly. VISION.md:32 ("Lean and fast") and agent.md:21 ("State
is tabs, not transcript"): a tab that advertises "Max Sets: 8" in its config but
holds 50 is misleading to the human observing via the simulator (VISION.md:35-36).

## Suggested fix

App-shaped; no core or `apps/_lib/` edits.

1. In `apps/data_join/handler.py:283-295`, when `name not in state` and
   `len(state) >= max_sets`, evict the oldest entry before inserting (keep the
   dict's insertion order, e.g. `state.pop(next(iter(state)))`), so `len(state) <=
   max_sets` always holds. Keep `truncated = True` as the signal.
2. Keep `sets_state` as-is for the offline round-trip; do not change the result or
   interface shapes. #302 owns the separate projection work.
3. Observe with `python3 -c` calling `execute_data_join(sets=s, op="load", ...,
   max_sets=2)` five times: confirm `len(sets_state) == 2` and `truncated is True`
   from the third load on; then drive the same sequence in `python main.py -s` and
   read the rebuilt tab to confirm `Stored:` never lists more than `max_sets` sets.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

