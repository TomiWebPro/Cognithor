# [P1] complexity_audit / dead_symbol_scan / dup_code_scan walk the whole tree before enforcing max_files

- Status: done
- Area: waste
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `apps/complexity_audit/handler.py:191` (`os.walk`), `:417` (cap applied after)
  - `apps/dead_symbol_scan/handler.py:188` (`os.walk`), `:376` (cap applied after)
  - `apps/dup_code_scan/handler.py:177,192` (`os.walk`), `:361` (cap applied after)
  - `apps/test_selector/handler.py:170-172` (correct early-stop pattern for contrast)

## Problem
All three scanner apps collect every `.py` path in a full directory tree before
they apply the `max_files` cap:

```python
# complexity_audit:191-197 (same shape dead_symbol_scan:188, dup_code_scan:177/192)
for dirpath, dirnames, filenames in os.walk(resolved, topdown=True, followlinks=False):
    dirnames[:] = sorted((d for d in dirnames if d not in _EXCLUDE_DIRS), key=str.lower)
    for name in sorted(filenames, key=str.lower):
        if name.endswith(".py"):
            add(os.path.join(dirpath, name), resolved)   # appends every match, no cap

# complexity_audit:417 — cap only AFTER the entire tree was walked
if len(parsed) > max_files:
    truncated = True
    parsed = parsed[:max_files]
```

`dup_code_scan` also defaults to walking the whole working-dir tree with no
explicit paths. The walk visits and sorts every directory in the tree and
appends every match; `max_files` is enforced only on the collected list
afterwards. None of the three modules imports `time` or sets any deadline, so a
broad root stalls the turn with unbounded filesystem I/O even though results
are truncated. `test_selector` in the same batch stops as soon as `max_files`
is exceeded (`apps/test_selector/handler.py:170-172`), showing the intended
behavior.

This is **not a duplicate**: #006 fixes this exact defect for `file_search`
only (and is done), and #046 targets `file_watch`. These three dev scanner apps
are never named in any issue and contain their own copy of the defect.

## Why it matters (vision link)
VISION.md:24-25 "Lean and fast: context is rebuilt every turn ... Bloat is the
enemy"; VISION.md:33 "untruncated listings" / waste — unbounded traversal makes
an app action slow and unresponsive in the human-driven simulator.

## Suggested fix
App-shaped, no core change:
1. Stop the `os.walk` as soon as `max_files` paths are collected (mirror
   `test_selector:170-172`), e.g. via `break` out of both loops.
2. Add a `time.monotonic()` deadline check inside the walk loop and return a
   truncated result with `truncated=True` on expiry.
3. Keep the existing result shapes/caps; smoke-test via `python main.py -s` that
   scanning a broad root returns promptly with truncation indicated.

## Builder notes

Fix-dept run on `build/test`. Synced first: `git fetch origin && git merge
origin/main` → "Already up to date" (no conflict). All 13 issues named in the
job's candidate list (015, 023, 030, 046, 051, 053, 056, 059, 061, 065, 086,
090, 096) were already `Status: done` from prior runs, so per the "lowest-numbered
open P1 drift/bloat issue" rule I took #162 (P1, waste) — the only remaining open
P1 issue in the drift/bloat family (115/116 are `vision`, not drift/bloat). No
duplicate work; no other run has a commit or scheduler job for #162.

Stale-reference note: the three apps named in the issue
(`complexity_audit`, `dead_symbol_scan`, `dup_code_scan`) no longer exist in this
checkout — git history shows they were added by `dept/dev` then folded into the
single `apps/code_scan` app (commit `e2df5be`, "implement code_scan cluster SPEC
(SPLIT A)"; `code_scan/handler.py`'s own docstring lists all three among the
modes it absorbed). The exact defect survives there: `_collect_paths` did a
full `os.walk`/recursive-glob collection and only then did `_load_units` apply
`[:max_files - len(units)]`. Fixed it at the consolidated successor, which is
not in any dept's owned-app list (`dev` owns only `git`, `python_sandbox`,
`terminal`).

What changed (app-shaped, no core change):
- `apps/code_scan/handler.py`: `_collect_paths` now takes `limit` and `deadline`
  and checks them inside both the recursive-glob and `os.walk` branches — it
  breaks out of both loops as soon as `max_files` candidate paths are collected
  or the deadline expires, instead of walking the whole tree first. `_load_units`
  passes `budget = max_files - len(units)` plus a monotonic deadline
  (`SCAN_DEADLINE_S = 5.0`, a backstop for dir-heavy trees with few matches),
  still slices to the budget for safety, and now sets `tr_files=True` when the
  collection budget was filled or the deadline expired, so `truncated` is
  surfaced in the result (via `_finish`'s `src_tr`) rather than silently dropped.
  `import time` added. Result shapes, caps and mode semantics are unchanged.
- `apps/code_scan/manifest.py`: version 1.0.0 → 1.0.1; description documents the
  early-stop/deadline path-scan behaviour.
- No `core/`, `apps/_lib/`, README.md, BATCH-QUEUE.md, `queues/`, or dept-owned
  app-dir edits. No shared-helper request needed (app-local bounded traversal).

Verification (observe, don't assert):
- Direct observation on a synthetic 500-`.py` tree with `max_files=5`:
  `success=True files_scanned=5 finding_count=5 truncated=True elapsed=0.002s`
  (early-stop, no full walk). Small 3-file tree with `max_files=5`:
  `files_scanned=3 truncated=False` (unchanged). Glob `*.py` with `max_files=2`:
  `files_scanned=2 truncated=True`.
- `python3 tests/sim_observe.py` → EXIT=0; read key lines: `write->read
  roundtrip ... read_back='written by agent'`, file_watch/memory_search/cron_job/
  git/python_sandbox, `code_scan complexity: success=True ...`, `code_scan tab in
  context`, `OBSERVE SESSION COMPLETE` — no exceptions, no sim/runner drift.
- `python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed, no new
  failures vs the 3-passed baseline.

Commit: `fix: 162-three-scanner-apps-walk-full-tree-before-max-files-cap`
(this commit; resolve its hash with `git log --grep='^fix: 162-' --format=%H -1`).
