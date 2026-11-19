# [P1] step_check applies a user-supplied regex with no wall-clock deadline (ReDoS)

- Status: done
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
Fixed in `apps/step_check/handler.py` (+ manifest): added a per-search
monotonic deadline (`regex_timeout_seconds`, default 2s, clamp 0.1-15s) with a
one-shot POSIX SIGALRM backstop that interrupts a single catastrophic
`re.search` (alarm/handler/timer restored in `finally`; off-main-thread falls
back to the monotonic loop check). The text handed to the matcher is capped
(`_REGEX_TEXT_CAP` = 4096). Static vetting was added at `op=set` — nested
quantifiers (`_NESTED_QUANT_RE`) and ambiguous quantified alternation
(`_ambiguous_quantified_alternation`, e.g. `^(a|a)*$`) are rejected up front —
and patterns are re-vetted at `op=check` too, because a catastrophic pattern can
be seeded straight into `expectations_state` without passing through `op=set`.
Vetting is defense-in-depth only; the SIGALRM deadline is the real backstop.
Deadline failures return the app's existing structured failure shape
(`done(False, "regex execution timeout", ...)`); vet failures surface as a
`rule` issue / `op=set` error. Helpers kept local because `apps/_lib/` is
gate-owned (COORDINATION.md rule 2). No core changes, no new issues/apps, no
P2 / waste / leverage / dedupe-helper files touched.

Observed via the `python main.py -s` simulator path (`_dispatch`, open ->
execute -> READ context): full `python3 tests/sim_observe.py` session clean
(exit 0, 1713 lines, `OBSERVE SESSION COMPLETE`). Focused step_check session:
benign `^ok-[0-9]+$` check still `success: true, passed: true, issues: 0`;
`(a+)+$` rejected at `op=set` ("nested quantifiers (ReDoS risk)") visible in
context; seeded `((a)*)*$` (slips past static vetting) on 200 `a`s + `b` returned
`{"success": false, "error": "regex execution timeout"}` in 0.526s with
`regex_timeout_seconds=0.5` — no hang — and the failure showed in the agent
context (`step_check failed: regex execution timeout`). Control: the pre-fix
handler (HEAD~1) on the identical seeded input did NOT return within a 3s
subprocess timeout (exit 124), confirming the deadline is what prevents the
hang. Commit: `fix: 161-step-check-user-regex-no-execution-deadline-redos`.
