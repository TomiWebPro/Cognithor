# [P2] Shared `truncate_text()` returns ~19 chars more than `max_chars` on every capped field

- Status: done
- Area: waste
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `apps/_lib/output.py:7-16` — `truncate_text` reserves room for `marker` but not for the appended `" (N more chars)"` suffix
  - `apps/_lib/output.py:19-37` — `truncate_lines` inherits the overshoot on its char cap
  - `apps/_lib/output.py:40-72` — `compact_for_past_action` inherits it on every string field it stores
  - 60+ callers across the app tree, e.g. `apps/commit_message/handler.py:142,161,322`, `apps/run_control/handler.py:63,78`, `apps/code_gate/handler.py:120,131`, `apps/text_diff/handler.py:91`
  - Contrast: done #012 (helper introduced), #121/#142/#158/#206/#245 (caller extraction/drift) — none checks the helper's own arithmetic

## Problem

`truncate_text` computes `keep` so that `text[:keep] + marker` fits in
`max_chars`, then appends an additional `" (N more chars)"` suffix that was never
budgeted for:

```python
# apps/_lib/output.py:12-16
total = len(text)
if total <= max_chars:
    return text, False, total
keep = max(0, max_chars - len(marker))
return text[:keep] + marker + f" ({total - keep} more chars)", True, total
#                            ^^^^^^^^^^^^^^^^^^^^^^^^^^^^ not subtracted from keep
```

The suffix is `" (" + str(total - keep) + " more chars)"` — 18-19 characters for
realistic totals — so the returned string is always longer than the declared
cap. Measured against the shipped helper on a 100000-char input:

```
max_chars=   40  marker='\n... [truncated]' -> len=59    overshoot=+19
max_chars=  300  marker='...'               -> len=319   overshoot=+19
max_chars= 1200  marker=''                  -> len=1219  overshoot=+19
max_chars= 4000  marker='\n... [truncated]' -> len=4019  overshoot=+19
```

It overshoots for **every** `marker` value, including the common `marker=""`
callers, because the suffix is appended unconditionally. Because this is the
shared cap primitive, every app that carefully picked a `max_chars` budget gets a
field that is a constant ~19 chars too large, `truncate_lines` can overshoot its
char budget by the same amount plus its own trailing marker, and the surplus is
re-rendered into the rebuilt context on every turn.

This is not covered by the extraction/drift issues (#121/#142/#158/#206/#245),
which all assume the helper honors its own `max_chars` contract; nor by #199/#251,
which target specific note/title renderers rather than `apps/_lib/output.py`.

## Why it matters (vision link)

`VISION.md:24-25` — "context is rebuilt every turn, so **every wasted token in
`generate_interface()` is paid on EVERY turn**. Bloat is the enemy." and
`VISION.md:33` names waste/verbose interfaces as an audit lens. A cap helper that
silently violates its declared budget makes every downstream cap wrong by a
constant and re-pays that surplus on every rebuild. `VISION.md:18-20` ("Where
this goes": lean and fast) and the shared-helper leverage goal likewise depend on
`apps/_lib` primitives being trustworthy.

## Suggested fix

App-shaped, gate-owned (`apps/_lib/` — sole editor per `COORDINATION.md:19`);
builders should file a `_lib` request rather than editing it directly. One
session:

1. In `apps/_lib/output.py:15-16`, reserve room for the suffix too. The suffix
   depends on `keep`, so solve it deterministically, e.g.:
   `keep = max(0, max_chars - len(marker) - len(f" ({total - max(0, max_chars - len(marker))} more chars)"))`,
   then recompute the suffix from the final `keep` (its length is stable within a
   digit boundary); or iterate twice to a fixed point and clip the final string
   to `text[:max_chars]` as a hard backstop.
2. Keep the `(out, was_truncated, total)` return shape and the `total <= max_chars`
   fast path unchanged. Ensure `marker=""` callers also end at `<= max_chars`.
   Check `truncate_lines` still respects its own cap after the fix.
3. Verify by observation: call `truncate_text` with several `max_chars` values
   (40/300/1200/4000) and markers (default, `"..."`, `""`) on a long string and
   confirm `len(out) <= max_chars` and `was_truncated is True` in every case;
   then run `python3 tests/sim_observe.py` and read the output to confirm capped
   app interfaces still look correct (truncation marker present, no mid-line
   corruption).

## Builder notes
Batch-G (2fd2b86, merged 7fe86bc): fix + flipped/passing baseline or new regression test; targeted 74 passed + sim_observe green.

