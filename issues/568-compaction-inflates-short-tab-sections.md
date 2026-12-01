# [P2] Context compaction grows short tab sections; over-budget contexts can get longer and lose every app tab

- Status: done
- Area: waste
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - `core/app/app_manager.py:57` — `_CONTEXT_COMPACT_MARKER = "[compacted: {n} chars hidden]"` (~27 chars before the number is substituted)
  - `core/app/app_manager.py:59-70` — `_compact_tab_section()`: `:64` computes `hidden = len(text) - len(header)`, which counts the separator newline as hidden; `:66` returns `header + "\n  " + marker` with no check that the replacement is shorter
  - `core/app/app_manager.py:1091-1114` — `_apply_context_budget()`: `:1108-1113` applies `new = _compact_tab_section(old)` then `total -= len(old) - len(new)` with **no guard that `new < old`**; when `new > old`, `total` increases and the `if total <= budget: break` at `:1107` can never fire
  - `core/app/app_manager.py:1179-1180` — `get_agent_context()` calls the budget pass on the assembled `sections`, so the inflation reaches the exact prompt a human sees
  - `tests/test_core_window_exhausted_budget_smoke.py:31,85,95-105` — the only exhaustion smoke uses a 300-char body where compaction genuinely shrinks; `tests/test_core_window_compact_empty_body_smoke.py` pins the empty-body early return. Neither covers a short but non-empty body.

## Problem

Compaction replaces a tab body with a fixed-size marker. For any section whose body is shorter than the marker plus its two-space indent, the "compacted" section is **longer** than the original. Measured by calling the repo's own helper directly:

```
H\nX                          -> len 3  =>  'H\n  [compacted: 2 chars hidden]'          len 31   (+28)
H\nStatus: Open               -> len 14 =>  'H\n  [compacted: 13 chars hidden]'        len 32   (+18)
H\n<20 chars>                 -> len 22 =>  len 32   (+10)
H\n<27 chars>                 -> len 29 =>  len 32   (+3)
H\n<28 chars>                 -> len 30 =>  len 32   (+2)
H\n<40 chars>                 -> len 42 =>  len 32   (-10)   # only here does it shrink
```

The `chars hidden` figure is also wrong by one: `hidden = len(text) - len(header)` is `1 + len(body)`, so a one-character body is reported as "2 chars hidden".

Because the budget loop has no shrink guard, a section that grows makes `total` grow, so the loop keeps walking candidates instead of stopping. Observed on this checkout with `context_char_budget = 10` and three short ephemeral sections (`"H\nX"`, `"H2\nY"`, `"H3\nZ"`, total 15 chars):

```
before total = 15
after  total = 99
sections -> ['H\n  [compacted: 2 chars hidden]', ..., 3 compacted sections]
```

The assembled context ended up 84 characters **longer** than it started, with every eligible app tab reduced to a marker. Reachability: `#041`'s budget is a fixed 32k-character ceiling and neither persistent nor `__`-prefixed system tabs are eligible (`app_manager.py:1097-1103`). When an over-budget context is caused by exempt tabs (large `__list_apps__` catalog, many notes, long past actions), the loop first shrinks the large ephemeral sections and then reaches the short ones — which is exactly when it starts inflating the context and hiding all remaining tab state.

## Why it matters (vision link)

`VISION.md:24-25`: "context is rebuilt every turn, so every wasted token in `generate_interface()` is paid on EVERY turn. Bloat is the enemy." This guardrail is supposed to be the backstop against bloat, but under the conditions above it does the opposite. `VISION.md:22-23` requires a human to step into the agent's shoes via the simulator: replacing every short app tab with an uninformative `[compacted: N chars hidden]` line removes the very tab state the human is meant to observe, and the off-by-one count misreports what was hidden. `agent.md:29-37` (observe, don't assert) is why this is filed with measured helper output rather than a wording snapshot.

## Suggested fix

Keep this app-shaped/assembly-time — no change to stored `interface_text` and no core service edits outside the existing budget helper.

1. In `_compact_tab_section()` (`app_manager.py:59-70`), build the marker first and return `text` unchanged when `len(replacement) >= len(text)`. Compute the count from the body actually being hidden (`len(body)`), not `len(text) - len(header)`, so the marker does not include the separator newline.
2. In `_apply_context_budget()` (`app_manager.py:1108-1113`), add `if len(new) >= len(old): continue` so a compaction can never increase `total`, and optionally `break` when no candidate produced savings. This makes the pass monotonic and guarantees termination.
3. Add one observed smoke next to `tests/test_core_window_compact_empty_body_smoke.py`: inject a short (1–3 char) body under a tight budget and observe that the returned section keeps its full text, the stored `interface_text` is untouched, and the assembled context does not grow. Do not assert the marker's exact wording.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

