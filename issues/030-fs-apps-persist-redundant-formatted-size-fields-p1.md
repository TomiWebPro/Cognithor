# [P1] Filesystem apps persist redundant formatted fields in results (per-turn context bloat)

- Status: done
- Area: waste
- Found: 2026-11-16 by cognithor-audit
- App/core paths:
  - `apps/list_directory/handler.py:6-16,33-49,53-61`
  - `apps/file_search/handler.py:11-21,83-105,107-118`
  - `core/agent/runner.py:480-487` (records full execute `result` into past actions)
  - `sim_agent_service/simulator.py:474-486` (same: persists full `result`)
  - `core/app/app_manager.py:428-445` (`process_tab_operations` stores app-returned params/result into tab state that is re-rendered every turn)

## Problem
`list_directory` and `file_search` include both raw numeric sizes and preformatted display strings in structured results for every entry/match, then persist those full results in tab params and past actions even though the human/agent interface can derive formatting on demand.

Examples:

```python
# apps/list_directory/handler.py:41-48 (per entry)
entries.append({
    "name": entry.name,
    "type": "dir" if is_dir else "file" if is_file else "other",
    "size": size,
    "size_formatted": _format_size(size) if is_file else "-",
})
# and top-level totals: handler.py:53-61 include both total_size and total_size_formatted
```

```python
# apps/file_search/handler.py:88-105 (per match)
matches.append({
    "path": fp,
    "name": name,
    "type": "file",
    "size": size,
    "size_formatted": _format_size(size),
})
...
"type": "dir",
"size": 0,
"size_formatted": "-",
```

These results are returned from `execute()` and stored via `_update_tabs` params (`apps/list_directory/handler.py:118-131`, `apps/file_search/handler.py:171-183`), so the duplicated `*_formatted` fields live in DB-backed tab params and are also embedded in past-action JSON (`core/agent/runner.py:480-487`, `sim_agent_service/simulator.py:474-486`). Context is rebuilt every turn from this stored state, making the duplication a recurring cost for every listed/searched entry.

## Why it matters (vision link)
`VISION.md`: "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." and "Lean and fast..." Persisting presentation-only duplicates inflates stored results, past actions, and serialized context without adding information not already present in raw fields.

## Suggested fix
Optimize the persisted payload shape in an app-shaped way (no core change): keep raw fields (`size`, counts, paths/types) in execute results/tab params and compute formatted strings only when rendering `generate_interface()` (and in any compact `past_action_summary` text if needed). Remove or stop storing per-entry/top-level `size_formatted` (and similar display-only duplicates) from the structured result object that gets persisted/recorded, while preserving the same visible interface output. As an inventive extra, have both handlers share one formatting helper in `apps/_lib/` (or an equivalent app-local reuse) to avoid reimplementing `_format_size` logic in each app. Verify via `python main.py -s` that directory/search interfaces look the same to a human but stored/serialized results are smaller.

## Builder notes
- Removed display-only `size_formatted` / `total_size_formatted` from the structured results that get persisted into tab params and recorded in past actions, in `apps/list_directory/handler.py` and `apps/file_search/handler.py`. Raw fields (`size`, counts, paths/types) are kept. No core, `apps/_lib/`, README, BATCH-QUEUE or queue edits (formatting helper already existed in `apps._lib.fs`; no new shared helper needed — app-local render-time derivation).
  - `list_directory`: per-entry `size_formatted` and top-level `total_size_formatted` dropped from `execute_list_directory`; `generate_list_directory_interface` now derives them from `size`/`total_size` (file -> `format_size`, dir/other -> `-`, stat failure -> `?`).
  - `file_search`: per-match `size_formatted` dropped; unreadable-size matches carry a minimal `size_unknown: True` marker (dir -> `-`, file -> `format_size(size)`). Display strings are derived only in `generate_file_search_interface`.
  - Both renderers keep a read-only fallback to a legacy stored `size_formatted` value, so tab params persisted before this fix still render identically.
- Verified by observation, not assertion: direct smoke on a temp dir confirmed identical interfaces (`2.0 KB` / `2 B` / `-`) while results contain no formatted fields; legacy stored results still render their old strings. `python3 tests/sim_observe.py` -> exit 0, full READ session (`###` key lines, `OBSERVE SESSION COMPLETE`), no handler exceptions. `python3 -m pytest tests/test_apps_file_search.py -q` -> 3 passed, no new failures vs the 3-passed baseline.
- Code fix commit: `4c64682` — `fix: 030-fs-apps-persist-redundant-formatted-size-fields-p1`.
