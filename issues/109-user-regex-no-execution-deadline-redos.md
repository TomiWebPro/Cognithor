# [P1] User-supplied regex has no execution deadline (ReDoS) in `code_grep` / `csv_table`

- Status: done
- Area: security
- Found: 2026-11-17 by cognithor-audit (run #audit-2026-11-17)
- App/core paths:
  - `apps/code_grep/handler.py:140` (`re.compile(query ...)`), `:165-221` (per-line `pattern.search` at `:207`, no wall-clock check anywhere), `:14-16` (`_MAX_FILE_BYTES = 512*1024`)
  - `apps/csv_table/handler.py:149` (`re.compile(filter_value)`), `:153` (deadline set), `:165` (checked only every 512 rows), `:176` (`_matches` applies the regex per cell)

## Problem

With `regex=true`, the agent supplies an arbitrary Python regex which runs against lines up to 512 KB with no wall-clock bound. A pathological pattern plus a pathological line stalls the agent/simulator turn indefinitely:

```
execute code_grep {"query":"(a+)+$","regex":true,"path":"<allowed root>"}
# file contains a ~400 KB line of 'a'
```

`re.search` backtracks exponentially and `code_grep` has no `time.monotonic()` check in its match loop (`handler.py:206-221`). `csv_table` does have a deadline but only tests it every 512 rows (`:165`), so a single catastrophic match inside `_matches` (`:176`) can hang with no interrupt point. This is a concrete "missing execution timeout" gap distinct from #095, which covers only `sqlite_query`.

## Why it matters (vision link)

VISION.md:27 "timeouts enforced"; VISION.md:24-25 "context is rebuilt every turn … Lean and fast". A hung app execute makes the harness unobservable exactly when a human steps in via the simulator.

## Suggested fix

App-shaped. In `code_grep`, enforce a deadline around the scan (per-line elapsed checks or `signal.setitimer`/`SIGALRM`) and cap the length of line text fed to `pattern.search`; reject known-catastrophic patterns. In `csv_table`, move the deadline check inside `_matches`/the per-cell loop. Return a structured `{"success": false, "error": "regex timeout"}` and keep existing result shapes/caps unchanged. If a shared bounded-regex helper is warranted, request it via `proposals/_lib-requests.md` (gate owns `apps/_lib/`).

## Builder notes
- App-shaped fix, no core/`apps/_lib/` edits, no new apps/issues/proposals. Added a bounded-regex guard to both affected handlers:
  - `apps/code_grep/handler.py`: reject catastrophic nested-quantifier/alternation patterns before `re.compile` (`_CATASTROPHIC_RE`, catches `(a+)+`, `(a|a)+`, `(a{2,})+`, ...); enforce a 2s `time.monotonic()` scan deadline checked before every `pattern.search`; cap text fed to the engine at 4096 chars so a 512 KB line cannot backtrack unbounded. Timeouts/rejections return the existing structured failure shape via `_fail("regex timeout")` / `_fail("regex rejected: ... ReDoS risk")`.
  - `apps/csv_table/handler.py`: reject the same catastrophic pattern shapes before compile (plus a 500-char pattern cap); compile the regex once and pass it into `_matches`; move the soft-deadline check from every 512 rows to every row; cells are already capped at 200 chars by `_clean_cell`.
  - Bumped both manifests to 1.0.1 and documented the ReDoS guard.
- Observed: `python3 tests/sim_observe.py` exit 0, 1713 lines, `OBSERVE SESSION COMPLETE`, 0 uppercase `FAIL`; existing code_grep literal/regex/bad-regex/path-guard/caps observations all unchanged. Direct simulator-dispatch observation (`app_check.dispatch`, same path as `python main.py -s`): `execute code_grep {"query":"(a+)+$","regex":true}` -> `success=False, error="regex rejected: nested quantifier/alternation (ReDoS risk)"` in <1 ms and visible in the rebuilt context tab; benign `a+$` still matches (1 match). `csv_table` regex filter `(a+)+$` -> `success=False, error="Regex filter rejected: ... (ReDoS risk)"`; benign `pla.*` still matches (1 row). Both errors render in context, preserving human observability.
- Commit: `fix: 109-user-regex-no-execution-deadline-redos`.

