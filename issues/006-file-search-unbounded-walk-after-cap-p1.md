# [P1] `file_search` continues full `os.walk` after `max_results`, wasting I/O/time on large trees

- Status: done
- Area: waste
- Found: 2026-11-16 by cognithor-audit
- App/core paths: `apps/file_search/handler.py:57-104`

## Problem
`execute_file_search` caps stored matches but not traversal work:

```python
for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
    ...
    if _name_matches(name, query, case_sensitive):
        total += 1
        if len(matches) >= max_results:
            truncated = True
            continue  # keeps walking entire tree
        ...
```

Once `len(matches) >= max_results`, the code still visits every remaining file/dir under `root` to keep counting/flagging, so searching from a broad root (e.g. home or `/`) can be very slow and do unnecessary filesystem I/O even though results are already truncated.

## Why it matters (vision link)
VISION.md: "Lean and fast..." and bloat/waste are the enemy in a harness that rebuilds context every turn. Unbounded traversal makes an app action expensive and unresponsive, hurting the human-drivable simulator experience.

## Suggested fix
Concrete one-session app fix:
1. Introduce an explicit traversal/scan budget separate from returned results, e.g. `max_scanned_entries` (default sensible cap) and/or stop walking once `matches` reaches `max_results` if exact total is not required.
2. If early-stop is chosen, set `truncated = True` and report that scanning stopped at cap (e.g. `scanned_entries`, `scan_truncated`) so behavior is observable; optionally keep counting only up to a cheap limit.
3. Consider pruning common heavy dirs only if configurable/safe, but prefer a deterministic scan cap to avoid surprising misses. Keep semantics clear in the interface text.
4. Smoke-test in `python main.py -s`: run a search that hits the cap quickly and confirm it returns promptly with truncation indicated.

## Builder notes
- 2026-11-16: Updated `apps/file_search/handler.py` `execute_file_search` to add `max_scanned_entries` (default 20000), stop traversal when scanned entries exceed cap (`scan_truncated`), and break early when cap hit; exposed via execute params. Interface now shows scan-stopped note when truncated by scan cap. Kept existing match/total semantics (counts matches seen) and result shape extended with `scan_truncated`, `scanned_entries`.
- Observed: `python3 tests/sim_observe.py` completed successfully (no regressions in scripted flows). No commit created in this run.
