# [P1] Filesystem apps persist redundant formatted fields in results (per-turn context bloat)

- Status: open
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
(leave empty; builder fills in what it did + commit)
