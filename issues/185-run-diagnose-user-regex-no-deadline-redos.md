# [P1] run_diagnose applies a model-supplied regex with no execution deadline (ReDoS)

- Status: done
- Area: security
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `apps/run_diagnose/handler.py:190-208` (`_rule_ok`), especially `:202-203` (`if pattern and isinstance(value, str) and len(value) <= 2000:` then `re.search(str(pattern), value)`)
  - `apps/run_diagnose/handler.py:221,235-237` (`expect_json.rules` is taken from model input and each rule is passed to `_rule_ok`; only `rc` entries are visited)
  - `apps/run_diagnose/handler.py:69-72` (`_cap` checks `_cap.deadline`) and `:743` (`_cap.deadline = time.monotonic() + 5` in `execute_run_diagnose`) — the only wall-clock guard in the app, never consulted by `_rule_ok`
  - Contrast the already-fixed peers: `issues/109-user-regex-no-execution-deadline-redos-p1.md` (`code_grep`/`csv_table`), `issues/124-field-extract-redos-guard-bypass-no-deadline.md`, `issues/161-step-check-user-regex-no-execution-deadline-redos.md`

## Problem

`run_diagnose`'s `check` mode accepts a regex from the model in
`expect_json.rules[<key>].pattern` and runs it with a bare `re.search`:
the hard work is done in the C regex engine with no interrupt point.

```python
# apps/run_diagnose/handler.py:190-203
def _rule_ok(value, rule) -> bool:
    ...
    pattern = rule.get('pattern')
    if pattern and isinstance(value, str) and len(value) <= 2000:
        try:
            if not re.search(str(pattern), value):   # <-- no deadline, no vetting
                return False
        except re.error:
            return False
```

The handler *does* set a 5-second deadline (`handler.py:743`), but it is only
read by `_cap` (`handler.py:70`) when capping output rows/bindings *after* all
rule checks have finished. There is no check before/during `re.search` and no
nested-quantifier rejection, so a single catastrophic rule stalls the agent and
simulator turn indefinitely; `re.error` cannot help because the pattern is
valid Python regex.

Verified on current `main` by calling `_rule_ok` directly (no network/file I/O):

```
_rule_ok('a'*18+'!', {'pattern':'(a+)+$'}) -> 0.034s
_rule_ok('a'*20+'!', {'pattern':'(a+)+$'}) -> 0.136s
_rule_ok('a'*22+'!', {'pattern':'(a+)+$'}) -> 0.529s
_rule_ok('a'*24+'!', {'pattern':'(a+)+$'}) -> 1.863s
```

Scaling is ~2^n; a 30-character value (well inside the 2000-char allowance) is
~2 minutes of blocking backtracking, and a model can supply many rules via
`rc` up to 60. The same `expect_json` path is exercised through the simulator,
so a human rehearsing this turn hangs alongside production. The three existing
ReDoS issues name `code_grep`, `csv_table`, `field_extract` and `step_check`
explicitly; `run_diagnose` is not named in any open or done issue.

## Why it matters (vision link)

VISION.md:27 requires "timeouts enforced"; VISION.md:31 lists "missing timeouts"
as a first-class security audit area; VISION.md:22-23 requires a human to be able
to step through every app in the simulator — a turn that never returns breaks
that contract. The app's own 5s budget is advertised by its deadline variable but
is dead code on this path, so the safety boundary is illusory.

## Suggested fix

App-shaped, one session (dev/media-owned app dir; no core or `_lib/` edits):

1. In `apps/run_diagnose/handler.py`, guard `_rule_ok`'s `re.search` exactly as
   `step_check`/`field_extract` were guarded: reject nested quantifiers /
   alternation before compiling, cap pattern length, and enforce a real
   wall-clock deadline that can interrupt the C engine (`SIGALRM`/`ITIMER_REAL`
   with a monotonic fallback off the main thread). Reuse the existing
   `timeout_seconds`-style clamp and restore the previous handler/timer in
   `finally`; keep the 2000-char value cap.
2. Return the existing structured failure shape (e.g.
   `_fail('check', op, 'regex execution timeout')`) so the refusal is visible in
   the tab and `__past_actions__`; do not add a new result field.
3. Check the deadline before **each** rule, not just once in `_cap`, and keep
   result shapes/caps/`rc` semantics unchanged.
4. Observe via `python -m cli_service.server -s`: a benign rule still passes;
   `{"pattern":"(a+)+$"}` against a long non-matching value returns the timeout/
   rejection error in well under a second and renders in the rebuilt context.

## Builder notes
App-shaped fix in `apps/run_diagnose/handler.py` only — no core, `_lib/`, frozen or
dept-owned app-dir edits. Mirrors the existing `field_extract` (#124) / `step_check`
(#161) guards:

- Added `_NESTED_QUANT_RE` (nested quantifier / ambiguous-alternation rejection),
  a 2000-char pattern cap, and a `_RegexTimeout` exception. `_rule_ok` now vets the
  model-supplied pattern before compiling and runs it through `_regex_search`.
- `_regex_search` enforces a real wall-clock deadline: on the main thread a one-shot
  `SIGALRM`/`ITIMER_REAL` timer interrupts the C regex engine; off the main thread
  it uses the cooperative monotonic deadline check. Previous signal handler and
  timer are restored in `finally`.
- `_mode_check` checks the deadline before every rule (the old deadline lived only
  in `_cap`, after all rules had run) and converts a timeout/rejection into the
  existing structured failure shape `_fail('check', op, 'regex execution timeout')`,
  visible in the tab and `__past_actions__`; no new result field. Added a defensive
  `except _RegexTimeout` in `execute_run_diagnose` so no regex path can crash execute.
  Value cap (2000 chars), result shapes, caps and `rc` semantics unchanged.

Observed, not asserted: the reported `(a+)+$` against a long non-match now returns
in 0.000s (statically refused) with `success=False, verdict=error, error=regex
execution timeout`; benign rules still pass/fail normally; a shape that evades
static vetting (`(a?){24}$`) is interrupted by the SIGALRM backstop and returns the
same structured error with handler/timer restored. Drove the catastrophic rule
through the simulator (`_dispatch` → execute → rebuilt context): 0.051s, and the
`HARNESS [run_diagnose]: {"success": false, "error": "regex execution timeout"}`
entry is visible in `__past_actions__`.

Verification: `python3 tests/sim_observe.py` exited 0;
`python3 -m pytest tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q`
=> 21 passed, no new failures; `tests/test_apps_run_diagnose.py` => 3 passed.
Commit: `fix: #185 bound run_diagnose regex with deadline + ReDoS vetting`.
