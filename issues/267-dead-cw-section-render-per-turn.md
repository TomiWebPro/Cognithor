# [P2] Dead full-context render every turn in the deployed no-tiktoken CW path

- Status: done
- Area: waste
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `core/app/app_manager.py:1211-1219` — no-tiktoken fixed-point loop ends with `with_cw = _render_cw_section(used_tokens)`
  - `core/app/app_manager.py:1171-1196` — `_render_cw_section()` re-renders the CW tab via `_generate_interface()` then copies `sections` and `\n".join(secs)` over the whole assembled context
  - `core/app/app_manager.py:1222-1224` — the *only* other `with_cw` use is in the mutually-exclusive tiktoken branch
  - `core/app/app_manager.py:1228-1247` — the value actually returned is built from a separate `refresh_interface()` render; `with_cw` is never read on this path
  - Contrast: done #157 introduced the fixed-point loop to remove a double `_count_tokens()` encode; it did not cover this now-dead final assignment

## Problem

In the no-tiktoken branch of `get_agent_context()` — which #157's Builder notes identify as
the **deployed** configuration (`_TIKTOKEN_ENCODING is None`) — the last line of the
fixed-point loop computes a value that is never consumed:

```python
# core/app/app_manager.py:1211-1219
if _TIKTOKEN_ENCODING is None:
    used_tokens = 0
    for _ in range(4):
        candidate = _render_cw_section(used_tokens)
        nxt = len(candidate) // 4 if candidate else len(context_without_cw) // 4
        if nxt == used_tokens:
            break
        used_tokens = nxt
    with_cw = _render_cw_section(used_tokens)   # <-- assigned, never read
```

A grep for `with_cw` in `app_manager.py` finds only four occurrences: `:1219`, `:1222`,
`:1223`, `:1224`. The latter three live in the `else` (tiktoken) branch, so on the
no-tiktoken path the `:1219` result is dead. Worse, `_render_cw_section()` is not a cheap
length calculation: it calls `_generate_interface()` for the CW tab and then copies the
entire `sections` list and joins it back into one string (`:1183-1196`) — i.e. it builds a
full assembled context (~24k chars in the observed harness) purely to discard it. The
context that is actually returned comes from the later `refresh_interface()` at `:1233`.

So every single context rebuild in production pays for one extra CW handler call and one
extra full-context string join whose result is thrown away. This is strictly dead work:
removing the assignment cannot change `used_tokens`, the stored CW interface, or the
returned context.

This is a constant-factor waste, not unbounded growth — filed because it is provably dead,
on the hottest path in the harness, and uncovered by the 266 existing issues.

## Why it matters (vision link)

`VISION.md:24-25`: context is rebuilt every turn, so every wasted token in
`generate_interface()` is paid on **every** turn; bloat is the enemy. Here a whole extra
render + full-context build is paid on every turn for no result, in the deployed config.
`VISION.md:33` names waste in `generate_interface()` as an auditor lens. The dead render
also obscures the #157 fixed point's intent: a reader cannot tell which of the two
`with_cw` assignments feeds the returned context.

## Suggested fix

Core-local, one line, no app-dir changes:

1. Delete `core/app/app_manager.py:1219` outright. `_render_cw_section()` is a pure
   render (its own docstring says "without any DB writes"; `_generate_interface()` at
   `:547-583` only calls the handler and formats a string), so removal is behavior-neutral
   — the convergence loop at `:1212-1218` already leaves `used_tokens` at the fixed point,
   which is what `:1228-1233` persists and renders.
2. Leave the tiktoken branch (`:1220-1224`) untouched; its `with_cw` IS read at `:1223-1224`.
3. Observe with `python -m cli_service.server -s`: open `__context_window__`, advance
   several turns, and READ the rebuilt context. The displayed `used_tokens`/`max_tokens`
   and the CW section text must be byte-identical before and after; no other tab changes.
   Run `tests/sim_observe.py` and read the full output.
4. Do not reuse #157's Builder notes as proof — confirm the deployed `_TIKTOKEN_ENCODING is
   None` branch specifically, since that is the only branch containing the dead line.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.
