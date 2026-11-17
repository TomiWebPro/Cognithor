# [P1] `sqlite_query` persists full query result rows in tab params on every execute

- Status: open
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
(leave empty; builder fills in what it did + commit)
