# [P1] field_extract ReDoS guard is bypassable and regex execution has no deadline

- Status: done
- Area: security
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `apps/field_extract/handler.py:43-45` (narrow guard `_NESTED_QUANT_RE`)
  - `apps/field_extract/handler.py:97-110` (only pattern vetting)
  - `apps/field_extract/handler.py:124-131` (unbounded `re.search`)
  - `apps/field_extract/handler.py:12-20, 29-32` (no `time` import; caps)

## Problem

The app's only ReDoS mitigation is a regex that catches a single literal shape:

```python
# apps/field_extract/handler.py:43-45
_NESTED_QUANT_RE = re.compile(r"\([^()]*[+*][^()]*\)[+*{]")
```

It rejects `(a+)+` but not ambiguous-alternation exponential shapes such as
`^(a|a)*$` or `(a|aa)+$`. The untrusted pattern (up to 500 chars) is then
handed straight to a blocking matcher with no wall-clock bound:

```python
# apps/field_extract/handler.py:129
match = re.search(pattern, text, flags)
```

`text` can be up to 20,000 chars (`:30`). There is no `time` import anywhere
in the module (`apps/field_extract/handler.py:12-20`) and no per-app execution
timeout in `core/app/app_manager.py` or `core/agent/runner.py`. Demonstrated
locally: `^(a|a)*$` (8 chars, passes `_NESTED_QUANT_RE`) on `'a'*22+'b'` takes
~0.44 s and doubles per character — at the app's 20K-char cap this is an
effectively indefinite in-process hang that stalls the whole agent turn.

The module docstring (`:9-10`) explicitly claims ReDoS compliance via issue
#109, giving a false sense of safety. This is **distinct from #109**, which is
scoped to `code_grep` (`handler.py:140`) and `csv_table` (`handler.py:149`);
`field_extract` is a different app carrying its own broken control.

## Why it matters (vision link)

VISION.md:27 "timeouts enforced" and VISION.md:31 "missing timeouts"; the
"Lean and fast / every turn paid" and "human-drivable via the simulator"
principles — a hung app execute breaks the per-turn rebuild and a human's
ability to step into the agent's shoes.

## Suggested fix

App-shaped, no core change:
1. Add a wall-clock deadline (`time.monotonic()`) around the per-field
   `re.search` loop and bound the text length actually passed to `re.search`
   (a few KB); on expiry return the app's existing structured failure shape
   (`{"success": false, "error": "regex execution timeout"}`, see `:297-312`).
2. Broaden static vetting beyond `_NESTED_QUANT_RE` to reject ambiguous
   alternation/nested quantifiers in any grouping — but keep the deadline as
   the robust backstop, since static detection is never complete.
3. Keep existing caps unchanged. Observe via `python main.py -s` /
   `tests/sim_observe.py` that a benign pattern still extracts and that
   `^(a|a)*$` against a long `'a'`-run yields an observable structured failure
   instead of hanging.

## Builder notes
- App-shaped fix, no core/`apps/_lib/` edits, no new apps/issues/proposals. Only `apps/field_extract/{handler,manifest}.py` changed.
  - Broadened `_NESTED_QUANT_RE` to reject ambiguous alternation inside quantified groups, so `^(a|a)*$` and `(a|aa)+` are caught at parse time alongside `(a+)+`. This closes the exact bypass demonstrated in #124 (now rejected in ~0 ms).
  - Added a real wall-clock deadline: a per-pass `time.monotonic()` budget plus a one-shot `SIGALRM`/`ITIMER_REAL` timer that interrupts the C regex engine itself, so a catastrophic shape static vetting misses (e.g. 240 `a?` + required `b` against all-`a` text) cannot stall the turn. The previous handler/timer are restored in `finally`; off the main thread (signals unavailable) the cooperative pre-check + bounded input are the mitigation. New `timeout_seconds` param/config (default 2s, hard cap 10s); expiry returns the existing structured failure with `error="regex execution timeout"`.
  - Bounded text handed to the engine at 4096 chars (the issue's few-KB cap); snippets come from the same slice so match offsets stay meaningful, and `truncated` reflects the cap. Existing caps and result shapes unchanged; manifest bumped to 1.0.1 with the guard documented.
- Observed: `python3 tests/sim_observe.py` exit 0, 1713 lines, `OBSERVE SESSION COMPLETE`, 0 `FAIL`. Focused simulator-dispatch observation (same `app_check.dispatch` path as `python main.py -s`; this repo has no root `main.py`): benign extract still returns 3/3 rows visible in the rebuilt context tab; `^(a|a)*$` -> `success=False, error="...nested quantifiers (ReDoS risk)..."` in 0.03s; a no-match exponential pattern that evades the static guard -> `success=False, error="regex execution timeout"` at ~1.03s with `timeout_seconds=1`. Both failures render in context, preserving human observability. SIGALRM handler/timer verified restored after each search.
- Commit: `fix: 124-field-extract-redos-guard-bypass-no-deadline`.
