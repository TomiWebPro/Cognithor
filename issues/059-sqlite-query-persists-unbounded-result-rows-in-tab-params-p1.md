# [P1] `sqlite_query` persists full query result rows in tab params on every execute

- Status: done
- Area: waste
- Found: 2026-11-16 by cognithor-audit (run #current)
- App/core paths:
  - `apps/sqlite_query/handler.py:196-217` (`execute` builds `_update_tabs` with full stored result)
  - `apps/sqlite_query/handler.py:69-95` (result may include `columns`, `rows`, `row_count`, `query`, etc.)
  - `apps/sqlite_query/handler.py:139-193` (`generate_sqlite_query_interface` renders only a subset/preview)
  - `core/app/app_manager.py` (persists `params` JSON for tab updates; context rebuilt from tab state/interfaces every turn)

## Problem
After execution, `SqliteQueryHandler.execute` stores nearly the entire result object into tab params:
```python
stored = {k: v for k, v in result.items() if not k.startswith("_")}
result["_update_tabs"] = [{"app_id": "sqlite_query", "tab_label": tab_label, "params": {"result": stored}}]
```
(`apps/sqlite_query/handler.py:206-216`). For SELECT queries this includes `columns`, all returned `rows` (up to `max_rows`, default 50, capped at 500), the full `query`, and metadata. The interface renderer only displays a preview (first 20 rows, truncated query preview), but the persisted `params.result` retains the larger payload. On subsequent turns the tab state is carried in persisted params and can drive regenerated interface/context work, paying for data the UI does not show.

This is a concrete per-app instance of persisted result bloat not currently tracked in existing tab-param persistence issues (which focus on other apps/cases).

## Why it matters (vision link)
`VISION.md`: "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." Storing unneeded rows/fields in tab params increases stored state and recurring prompt/context cost, reducing leanness and making simulator observation noisier over long sessions.

## Suggested fix
App-shaped fix (one session):
1. Before emitting `_update_tabs`, compact the persisted `result` to what the interface actually needs: e.g. keep `success/error/dbPath`, query preview (or hash/omitted full text if very long), `columns`, a bounded row preview (matching render cap), `row_count`, `truncated`, and summary counts; drop excess rows/cells beyond the render budget and avoid duplicating large strings.
2. Reuse `apps/_lib/output.py` truncation helpers (and/or a small app-local compaction helper) to cap serialized size consistently; ensure `get_action_summary`/past-action behavior remains accurate.
3. (Inventive) Add a short persisted marker like `rows_omitted` or `params_truncated` in the stored result so the interface can transparently indicate that stored state is compacted, improving human observability without retaining full data.
4. Validate via `python main.py -s` that executing a multi-row query keeps the tab readable while stored/rendered state stays bounded across turns.

## Builder notes
- App-shaped fix in `apps/sqlite_query/handler.py` only — no core, `apps/_lib/`, README, BATCH-QUEUE or queue edits.
  - Added `_PERSIST_ROW_CAP = 20` / `_PERSIST_QUERY_CHARS = 200` and `_compact_result_for_tab_params()`. `SqliteQueryHandler.execute` now calls it before writing `_update_tabs` `params.result`: stored `rows` are capped at 20 (the interface render budget), the query preview is capped at 200 chars, and `rows_omitted` / `query_persist_truncated` / `params_compacted` flags record what was dropped. `row_count`, `truncated`, `columns`, `success`, `query_mode`, `dbPath`, `elapsed_ms` and write-mode fields stay intact; the immediate execute return is unchanged.
  - `generate_sqlite_query_interface` now adds the omitted-row count to its "... and N more rows" line (using `rows_omitted`) and shows a "stored result compacted..." note when `params_compacted` is set, so a human re-reading the rebuilt tab still sees the true result size.
  - No new shared helper in gate-owned `apps/_lib/`; the generic `compact_result_for_tab_params` primitive was already requested in `proposals/_lib-requests.md` (issue #056).
- Verified by observation, not assertion: a 50-row SELECT returned 50 rows from `execute()` while persisted params held 20 rows with `rows_omitted: 30` and `row_count: 50`; the rebuilt interface showed "Rows: 50", "... and 30 more rows" and the compaction note. A 2-row query left no compaction flags. `python3 tests/sim_observe.py` -> exit 0, 536 `###` sections, `OBSERVE SESSION COMPLETE`, no handler exceptions. `python3 -m pytest tests/test_apps_file_search.py -q` -> 3 passed, no new failures vs the 3-passed baseline.
- Code fix commit: `4f1a442` — `fix: 059-sqlite-query-persists-unbounded-result-rows-in-tab-params-p1`.
