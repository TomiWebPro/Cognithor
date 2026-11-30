# [P2] Xfail baseline is stale and allows unexpected passes to hide regressions

- Status: open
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
