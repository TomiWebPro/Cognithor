# [P2] CW fixed-point loop rebuilds the entire assembled context 3–4× per context build just to measure its length

- Status: done
- Area: waste
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `core/app/app_manager.py:1171-1196` — `_render_cw_section(used)` re-renders the CW handler **and** joins a copy of every assembled section into a full context string
  - `core/app/app_manager.py:1211-1218` — no-tiktoken fixed-point loop calls it up to 4 times; `candidate` is read only as `len(candidate) // 4`
  - `core/app/app_manager.py:1219` — the dead final render (already filed separately as open #267)
  - `core/app/app_manager.py:1228-1247` — the value actually returned is built from a separate `refresh_interface()` render, so none of the loop's full strings reach the model
  - `core/agent/runner.py:123` and `:208` — `AgentRunner.run()` builds context twice per turn, doubling the cost

## Problem

The deployed no-tiktoken path (`_TIKTOKEN_ENCODING is None`) needs only a character count for the CW display, but it obtains that count by materializing the whole context string repeatedly:

```python
# core/app/app_manager.py:1171-1196
def _render_cw_section(used: int) -> str:
    iface = self._generate_interface(...)       # CW handler render
    ...
    secs = list(sections)                        # copy of ALL sections
    secs.append(_format_section(...))
    return "\n".join(secs)                       # FULL context (~24k chars)

# core/app/app_manager.py:1211-1218
if _TIKTOKEN_ENCODING is None:
    used_tokens = 0
    for _ in range(4):
        candidate = _render_cw_section(used_tokens)   # full render + full join
        nxt = len(candidate) // 4 if candidate else len(context_without_cw) // 4
        if nxt == used_tokens: break
        used_tokens = nxt
    with_cw = _render_cw_section(used_tokens)          # dead (#267)
```

`candidate` is used **only** for `len(candidate)`. Per context build that is ~3–4 full-context joins (~24 KB each) plus the dead final one; with the two builds per turn it is ~6–10 throwaway joins and ~150–240 KB of transient string allocation. It also re-renders the CW `generate_interface()` on every iteration. Nothing in the loop is token-bloat in the returned prompt — it is pure per-turn CPU/allocation on the hottest path in the harness.

This is distinct from open #267, which names only the single unread assignment at `:1219` and whose suggested fix is "delete that line". #267's deletion leaves the loop's 3–4 full-context renders untouched. Done #157 removed a double `_count_tokens()` encode, not these joins.

## Why it matters (vision link)

VISION.md:24-25 — "context is rebuilt every turn, so every wasted token in `generate_interface()` is paid on EVERY turn. Bloat is the enemy." The wasted work here is per-turn re-render/assemble cost rather than sent tokens, but it is on the same critical path: every agent turn pays it several times for a number that can be computed from section lengths without joining them.

## Suggested fix

Core change is unavoidable here — the fixed-point assembler lives in frozen `core/app/app_manager.py`, and no app can intercept a context rebuild (VISION.md:12-15). Keep it minimal and behavior-neutral:

1. Split `_render_cw_section` into (a) a section-only renderer that returns just the formatted CW section text, and (b) the current full-join wrapper for the tiktoken branch and final assembly.
2. In the no-tiktoken loop, render only the CW section and compute `len(candidate) == len(context_without_cw) + 1 + len(cw_section)` (matching the exact join/separator layout) instead of building the full string. Leave the tiktoken branch and the displayed `used_tokens` math unchanged.
3. Apply #267's dead-line deletion separately. Verify with `python -m cli_service.server -s` / `tests/sim_observe.py` that the displayed CW figure and returned context are byte-identical before and after.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

