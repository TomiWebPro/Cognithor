# [P2] Xfail baseline is stale and allows unexpected passes to hide regressions

- Status: done
- Area: leverage
- Found: 2026-11-25 by manual project audit
- App/core paths:
  - `tests/` — 46 non-strict xfail markers found by static audit
  - full pytest run on `main` — 41 xfailed and 51 xpassed
  - `issues/239-runner-rejected-command-error-results-drift.md` — one known broken xfail harness
  - multiple done issues still referenced by xfail markers

## Problem

Many tests are marked xfail without `strict=True`, and a substantial number now pass unexpectedly. Some markers cite issues already marked done. This makes the suite noisy and allows fixed behavior to regress later without failing CI.

## Why it matters (vision link)

`agent.md:27-37` requires essential tests that protect the human-simulation loop. A stale xfail baseline obscures whether that loop is actually protected.

## Suggested fix

Triage every xfail: delete obsolete markers, convert fixed cases to normal tests, and keep genuinely expected failures strict and linked to an open issue. Add a CI report for xpasses and forbid unexplained xpasses.

## Builder notes

- Triaged every xfail-bearing test file (44 files, 306 test cases) before
  changing anything: 55 unexpected passes from 26 marker groups, 36 genuine
  xfails, and 5 stale "known baseline" failures.
- Removed the 26 obsolete non-strict `xfail` decorators. Those cases now pass
  and remain in the suite as ordinary regression tests; if the fix regresses,
  they fail normally instead of being swallowed as XPASS.
- The 20 remaining markers are strict (`strict=True`, and the global
  `xfail_strict = true` in `pyproject.toml` prevents new non-strict markers
  from being silently added). Every `reason=` still names its drift/open issue,
  so a future fix shows up as a failing XPASS that must be triaged.
- Deleted `tests/test_core_tab_ops_update_forged_key_baseline.py`: it pinned
  the #260 product bugs as expected behaviour, but #260 is fixed and fully
  covered by `tests/test_core_tab_ops_update_tabs_harness_keys_fix.py`.
- `test_context_window_only_world_refreshes_budget_and_tokens` is a genuine
  open drift (no-tiktoken CW accounting, #267/#298), so it is now
  `xfail(strict=True)` linked to those issues rather than a silent failure.
- Verified rerun of all 44 touched/xfail-bearing test files:
  `263 passed, 37 xfailed, 0 xpassed, 0 failed` (exit 0). With
  `xfail_strict = true`, any future unexpected pass is a hard failure.
