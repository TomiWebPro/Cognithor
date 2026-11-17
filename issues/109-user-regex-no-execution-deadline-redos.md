# [P1] User-supplied regex has no execution deadline (ReDoS) in `code_grep` / `csv_table`

- Status: open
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

