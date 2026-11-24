# [P1] `file_search` persists full match payloads in tab params despite capped interface

- Status: done
- Area: waste
- Found: 2026-11-17 by cognithor-audit (run #current)
- App/core paths:
  - `apps/file_search/handler.py:118-136` (`execute_file_search` returns full `matches` array)
  - `apps/file_search/handler.py:166-176` (interface renders only first 20 matches)
  - `apps/file_search/handler.py:198-207` (`execute` stores full `stored` result, including `matches`, in `_update_tabs` params)
  - `core/app/app_manager.py:428-447,620-635` (tab params merged/persisted as JSON; rebuilt every turn)

## Problem
`file_search` correctly caps traversal/returned work in some cases, but when a labeled tab is updated it persists the entire result payload into tab params:

```python
stored = {k: v for k, v in result.items() if not k.startswith("_")}
result["_update_tabs"] = [{
    "app_id": "file_search",
    "tab_label": tab_label,
    "params": {"result": stored},  # includes full matches list
}]
```

`generate_file_search_interface` only displays the first 20 matches (`matches[:20]`), yet the stored params keep every returned match (each with full path/name/type/size fields). These params live in `agent_open_apps`, are JSON-merged on updates, and participate in per-turn context/state handling, so large result sets create avoidable DB and memory bloat even when the visible interface is small.

## Why it matters (vision link)
VISION.md: "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." and "Lean and fast...". Persisting data the UI does not need compounds cost across turns and makes the simulator/human view heavier than necessary.

## Suggested fix
App-shaped, one-session fix in `apps/file_search/handler.py`:
1. When building `_update_tabs` params, store a compact result for tab state (e.g. keep query/root/counts/truncation flags/scan stats and only a small sample of matches needed for rendering, or enough for the interface) instead of the full `matches` array.
2. Ensure `generate_file_search_interface` can render from the compact stored shape (and still shows truncation/counts accurately). Keep the execute return value useful, but avoid persisting bulky fields in tab params.
3. Add/adjust compact `past_action_summary` usage if needed so observability remains clear without large blobs.
4. (Inventive) consider a small shared helper in `apps/_lib/output.py` for "compact tab-state result" reuse across apps that persist `result` into params, but keep the change minimal and localized if time is tight.

## Builder notes
- App-shaped fix in `apps/file_search/{handler,manifest}.py` only — no core, `apps/_lib/`, README, BATCH-QUEUE or queue edits (no shared helper needed; the generic tab-param compactor remains a gate-owned request).
  - Added `_PERSIST_MATCH_CAP = 20` and `_compact_result_for_tab_params()`. `FileSearchHandler.execute` now builds `_update_tabs.params.result` through it before persisting: `matches` is capped to 20 (the interface render budget) and `matches_omitted` / `params_compacted` flags record what was dropped. All outcome metadata (`success`, `match_count`, `returned_count`, `truncated`, `scan_truncated`, `scanned_entries`, `query`, `search_root`, `case_sensitive`, `past_action_summary`) stays intact; the immediate `execute()` return is unchanged, so the current-turn observation is identical.
  - `generate_file_search_interface` now adds `matches_omitted` to its "... and N more matches" line (so the true count stays visible from the compact stored shape) and shows a "(stored result compacted for tab params; re-run execute for full detail)" note when `params_compacted` is set. Small result sets produce no flags and render exactly as before.
  - `manifest.py` bumped to 1.0.1 and documents that tab state stores a capped preview with counts.
- Verified by observation, not assertion: a 30-match search returned all 30 from `execute()` while persisted params held 20 with `matches_omitted: 10` / `params_compacted: True`; the rebuilt interface still showed "Matches: 30", "... and 10 more matches" plus the compaction note; a 1-match result was untouched. `python3 tests/sim_observe.py` -> exit 0, full session (`### write->read roundtrip ... read_back='written by agent'`, `OBSERVE SESSION COMPLETE`), no handler exceptions. `python3 -m pytest tests/test_apps_file_search.py -q` -> 3 passed, no new failures vs the 3-passed baseline.
- Code fix commit: `0972c42` — `fix: 065-file-search-persists-full-matches-in-tab-params-p1`.
