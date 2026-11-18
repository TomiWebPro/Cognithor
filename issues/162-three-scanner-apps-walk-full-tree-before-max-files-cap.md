# [P1] complexity_audit / dead_symbol_scan / dup_code_scan walk the whole tree before enforcing max_files

- Status: open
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
(leave empty; builder fills in what it did + commit)
