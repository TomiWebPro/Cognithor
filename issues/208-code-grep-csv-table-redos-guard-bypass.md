# [P0] `code_grep` / `csv_table` ReDoS guard misses nested quantified groups and the deadline cannot interrupt `re.search`

- Status: done
- Area: security
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `apps/code_grep/handler.py:31` — `_CATASTROPHIC_RE = re.compile(r"\([^()]*(\+|\*|\{|\|)[^()]*\)(\+|\*|\{)")`
  - `apps/code_grep/handler.py:155-156` — only vetting gate; `:173` sets a 2 s deadline; `:227-231` checks it before a single blocking `pattern.search(line[:4096])`
  - `apps/csv_table/handler.py:32` — byte-identical guard copy; `:164-169` vetting gate; `:175` deadline; `:189-201` per-row check then `compiled.search(cell)`
  - `apps/csv_table/handler.py:22,77-84` — `_CELL_MAX = 200` caps the cell, but one search on 200 chars is enough to hang
  - `apps/field_extract/handler.py:53-92` — the correct SIGALRM-backed fix (from done #124); `apps/run_diagnose/handler.py:26` — same pattern (done #185)

## Problem
The shipped #109 mitigation in these two apps has two independent holes:

```python
# apps/code_grep/handler.py:31 (identical at apps/csv_table/handler.py:32)
_CATASTROPHIC_RE = re.compile(r"\([^()]*(\+|\*|\{|\|)[^()]*\)(\+|\*|\{)")

# apps/code_grep/handler.py:227-231
if time.monotonic() > deadline:
    return _fail("regex timeout")
if not pattern.search(line[:_REGEX_INPUT_CAP]):   # ONE C-level call, no interrupt
    continue
```

1. **Static guard is bypassable.** The character class `[^()]*` cannot span an inner group, so nested quantified groups slip through. Measured on this box: the guard matches `(a+)+$` (True) but **does not** match `((a+))+$` or `(((a+)))+$` (False). `re.search("((a+))+$", "a"*n + "!")` took 0.028 s at n=18, 0.118 s at n=20 and 0.452 s at n=22 — it doubles per added character, so 200 chars (csv_table's whole cell cap) or 4096 chars (code_grep's line cap) never returns.
2. **The deadline is cooperative, not enforced.** Both apps check `time.monotonic()` *before* handing text to the C regex engine (`code_grep:227`, `csv_table:189` → `_matches:83`). A single catastrophic `re.search` cannot be interrupted by a check that runs outside it, so the 2 s / `--timeout_seconds` budget is unenforceable and a model-supplied pattern stalls the agent turn indefinitely.

Done #124 fixed exactly this class of bug in `field_extract` with a SIGALRM-backed `_regex_search` (`apps/field_extract/handler.py:60-92`), and #185 did the same for `run_diagnose`; `code_grep` and `csv_table` were left with #109's original static guard + cooperative check. No open issue covers these two apps' residual bypass.

## Why it matters (vision link)
VISION.md:26-27 — "Safe by default: ... timeouts enforced"; VISION.md:31 — "missing timeouts" is the first security lens. VISION.md:22-23 — a human must always be able to step into the agent's shoes via the simulator; a turn stuck in an uninterruptible C call is not observable or recoverable.

## Suggested fix
App-shaped, no core edits:
1. In both `code_grep` and `csv_table`, adopt the bounded-search shape from `apps/field_extract/handler.py:60-92`: a one-shot `SIGALRM`/`ITIMER_REAL` timer around the `re.search` call with the existing handler and timer restored in `finally`, plus the cooperative deadline as the off-main-thread fallback. Route `pattern.search` (`code_grep:231`) and `compiled.search` (`csv_table:83`) through it, keeping the existing `regex timeout` / `regex rejected: ... ReDoS risk` result shapes.
2. Broaden the static vetting so a group whose closing `)` is followed by a quantifier is rejected even when nested (`((a+))+`, `(((a+)))+`, `(a+(b+))+`); keep rejecting the shapes already covered so #109's observations do not regress.
3. Four apps now carry near-identical guard copies. Builders cannot edit `apps/_lib/`; either keep the local copies for now or file a `_lib` request via `proposals/_lib-requests.md` for a shared `regex_guard` helper as a follow-up.

Verify by observation (do not assert wording): in `python -m cli_service.server -s`, run `code_grep` with `query="((a+))+$", regex=true` against a line of ~30 `a`s plus `!` and observe a structured rejection/timeout in the rebuilt tab within ~1 s, and confirm a benign pattern still matches. Repeat with `csv_table` regex filtering on a 200-char cell. Confirm the timer is restored afterwards by running a normal search in the same session.

## Builder notes
Fixed on `build/test` (commit `fix: 208-code-grep-csv-table-redos-guard-bypass`). App-shaped: `apps/code_grep/handler.py` and `apps/csv_table/handler.py` only — no core/`apps/_lib/`/README/BATCH-QUEUE/queues edit. Both handlers carry the same `#208: local stand-in for gate-owned apps/_lib/regex_guard helper` note; the request is appended to `proposals/_lib-requests.md` (gate owns `_lib/`).
- Static vetting replaced the flat `_CATASTROPHIC_RE` with `_catastrophic_regex()`: a per-group stack that skips escapes/character classes and rejects a quantified group whose body also quantifies at any nesting depth. Observed rejected: `(a+)+$`, `(a|a)*`, `((a+))+$`, `(((a+)))+$`, `(a+(b+))+`; observed allowed: `(a)+`, `((a))+`, plain `a+`, `[+*]+`. Both apps agree.
- Added the SIGALRM/ITIMER_REAL `_regex_search` shape from done #124 with handler + previous timer restored in `finally` and an off-main-thread cooperative fallback. `code_grep` routes `pattern.search` through it and returns `_fail("regex timeout")` on `_RegexTimeout`; `csv_table` routes `_matches` through it and maps the hard timeout to its existing `timeout_exceeded`/`truncated` result (no broad-except crash). Result wording/shapes otherwise unchanged.
- Observed: with a 0.15 s deadline a catastrophic pattern raised `_RegexTimeout` in ~0.150 s on both apps and the previous SIGALRM handler was restored; a benign search still matched afterwards. End-to-end via the handler path, `code_grep` with `query="((a+))+$"` on a 30-`a` line and `csv_table` with the same regex filter returned structured rejections in ~0.000/0.002 s, while benign greps/filters still matched.
- Verify: `python3 tests/sim_observe.py` exit 0; `python3 -m pytest tests/test_apps_file_search.py -q` shows no new failures.
