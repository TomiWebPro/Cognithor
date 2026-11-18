# [P1] step_check applies a user-supplied regex with no wall-clock deadline (ReDoS)

- Status: open
- Area: security
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `apps/step_check/handler.py:36` (`_MAX_PATTERN_CHARS = 200`)
  - `apps/step_check/handler.py:188` (pattern only length-capped when stored)
  - `apps/step_check/handler.py:298` (`op=set` only checks `re.compile`, which is cheap)
  - `apps/step_check/handler.py:384` (`re.search(pattern, text_value)` with no bound)
  - `apps/step_check/handler.py:344,395` (deadline checked before loops, cannot interrupt one search)
  - `apps/step_check/handler.py:30` (`_HARD_MAX_CHARS = 1000` matcher input)

## Problem
`step_check` lets an agent register a named expectation whose rules carry a
`pattern` regex, then runs that regex against an observed result value:

```python
# apps/step_check/handler.py:186-188 — pattern is only length-capped
pattern = rule.get("pattern")
if isinstance(pattern, str) and pattern:
    clean["pattern"] = pattern[:_MAX_PATTERN_CHARS]   # 200 chars

# apps/step_check/handler.py:294-300 — op=set validates ONLY that it compiles
try:
    re.compile(pattern)
except re.error:
    return done(False, f"Invalid regex pattern for key '{key}'.")

# apps/step_check/handler.py:381-384 — op=check runs it unbounded
text_value, was, _ = truncate_text(str(value), max_chars=max_chars, marker="...")
matched = re.search(pattern, text_value) is not None
```

`re.compile()` is cheap; matching is not. Both the pattern (`expect_json`) and
the text (`result_json`) are agent/model-controlled. A catastrophic pattern such
as `(a+)+$` over `'a'*1000+'b'` backtracks exponentially — reproducing locally
with the app's own 1000-char cap hung the process past a 120 s timeout. The
`time.monotonic() > deadline` guards at `:344,:395` sit *before* each loop
iteration and cannot interrupt a single blocking `re.search`, so one rule can
stall the whole agent turn indefinitely. Static vetting is absent (unlike the
narrow `_NESTED_QUANT_RE` in `field_extract`).

This is **not a duplicate**: #109 is scoped to `code_grep`/`csv_table` and #124
to `field_extract`; per the established convention each app carries its own
broken control. `step_check` is one of the 27 apps never named in any issue and
has its own independent untrusted-regex path.

## Why it matters (vision link)
VISION.md:27 "Safe by default ... timeouts enforced" and VISION.md:31 "missing
timeouts"; agent.md Testing rules (the simulator is the contract) — a hung
`execute` breaks the per-turn `generate_interface()` rebuild and a human's
ability to step into the agent's shoes via `python main.py -s`.

## Suggested fix
App-shaped, no core change:
1. Reject catastrophic patterns at `op=set` (nested quantifiers / ambiguous
   alternation), keeping that only as defense-in-depth.
2. Enforce a wall-clock deadline around each `re.search` and bound the text
   actually passed to the matcher to a few KB; on expiry return the app's
   existing structured failure (`done(False, "regex execution timeout", ...)`)
   rather than hanging.
3. Observe via `python main.py -s` / `tests/sim_observe.py` that a benign
   pattern still checks and that `(a+)+$` on a long `'a'`-run yields an
   observable failure instead of blocking.

## Builder notes
(leave empty; builder fills in what it did + commit)
