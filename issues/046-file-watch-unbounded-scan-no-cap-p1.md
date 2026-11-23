# [P1] `file_watch` snapshot collection has no entry/time cap (unbounded scan can stall turns)

- Status: done
- Area: waste
- Found: 2026-11-16 by cognithor-audit (run #manual)
- App/core paths:
  - `apps/file_watch/handler.py:22-83` (`_build_snapshot` walks/scans and stats every entry with no max entry count or deadline)
  - `apps/file_watch/handler.py:86-114` (`execute_file_watch` returns snapshot over the full collected set)

## Problem
`file_watch` collects a full filesystem snapshot before diffing/returning results, but collection is unbounded:

```python
# apps/file_watch/handler.py
if recursive:
    for dirpath, dirnames, filenames in os.walk(abs_path, followlinks=False):
        ...
        snapshot[rel] = _entry_info(...)
else:
    with os.scandir(abs_path) as it:
        for entry in it:
            ...
            snapshot[entry.name] = _entry_info(entry.path, is_dir=is_dir)
```

There is no cap on number of entries visited/stated and no time/scan budget. Watching a large tree (repo with vendor dirs, home, or broad path) can block the app execute path for a long time, making the simulator/agent turn unresponsive. This is distinct from `issues/023-file-watch-unbounded-snapshot-persistence-p1.md` (persistence/result bloat of the produced snapshot); even with bounded storage, collection itself remains unbounded.

## Why it matters (vision link)
`VISION.md`: "Safe by default..." and "Lean and fast..." require bounded, responsive behavior; waste/unbounded work harms per-turn latency. `agent.md` Testing rules require the simulator to remain human-drivable/observable — a hanging scan breaks a human's ability to step into the agent's shoes for that action.

## Suggested fix
App-shaped, one-session fix in `apps/file_watch/handler.py`:
1. Enforce a deterministic scan budget (e.g. `max_entries`, defaulting to a safe value like 2000-5000) during `_build_snapshot`; stop traversal once reached and return a clear truncation signal (`snapshot_truncated`, counts/limits, path) instead of walking indefinitely.
2. (Inventive optimization nobody asked for) add an optional lightweight `fast`/metadata mode or skip `os.stat` detail when budget pressure is hit, and prefer a bounded, stable iteration order so repeated watches are predictable.
3. Surface truncation/limits in the result and `generate_interface` so humans/agents can observe that coverage was partial and refine `path`/`recursive` scope.
4. Keep diff semantics correct for the collected (bounded) snapshot and avoid changing command schema except additive optional params if needed.

## Builder notes
- Bounded the filesystem scan itself in `apps/file_watch/handler.py` (no core or `apps/_lib/` edits; issue #023 separately bounded the returned/persisted payload).
  - `_MAX_SCAN_ENTRIES = 2000` hard cap with `_scan_limit(app_config)` — per-agent `max_scan_entries` may only tighten it, never raise it. `_build_snapshot` now returns a `scan_truncated` flag and stops traversal at the budget in both flat (`os.scandir`) and recursive (`os.walk`) modes, pruning descent and skipping all `os.stat` work past the cap. Entry order is stable (sorted filenames/dirs) so repeated bounded watches are predictable. Diff semantics are unchanged for the collected set.
  - Result carries `scan_truncated` + `scan_limit` (`snapshot_truncated` is now true when either the scan or the stored sample is truncated); interface shows `Scan: truncated at N entries — narrow path or recursive scope`. `manifest.py` bumped to 1.0.2 and documents the cap.
- Verified by observation, not assertion: a 2300-file flat watch returned exactly 2000 entries with `scan_truncated=True`; config `max_scan_entries=25` returned 25, config `99999` clamped to the 2000 hard cap; recursive mode capped at 50 returned a stable sorted sample; a 3-file dir showed no truncation flags.
- `python3 tests/sim_observe.py` exit 0 (`OBSERVE SESSION COMPLETE`, no handler exceptions); `python3 -m pytest tests/test_apps_file_search.py -q` showed 3 passed (no new failures vs the 1-known-failure baseline).
- Scope: only `apps/file_watch/{handler,manifest}.py` and this issue file. No README.md, BATCH-QUEUE.md, or queues/ edits. Commit: `c59dff6` — `fix: 046-file-watch-unbounded-scan-no-cap-p1`.
