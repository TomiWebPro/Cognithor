# [P1] `sqlite_query` renders result cells and column names at unbounded width, with no final render cap

- Status: done
- Area: waste
- Found: 2026-11-28 by cognithor-audit (issue-finder run)
- App/core paths:
  - `apps/sqlite_query/handler.py:373` — `columns = [col[0] for col in cur.description]`: SQL column aliases are stored verbatim; `_truncate_cell()` (`:214-219`) is applied only to row values, never to column names.
  - `apps/sqlite_query/handler.py:502` — `Columns: {', '.join(str(c) for c in cols)}` emits every column alias raw, unbounded.
  - `apps/sqlite_query/handler.py:506-511` — row loop appends `f"{col}={val!r}"` for every cell and joins them into a single line; neither the `col` prefix nor the joined line has a width bound.
  - `apps/sqlite_query/handler.py:537` — `return "\n".join(lines)`: no `truncate_lines()` / `truncate_text()` call anywhere on the render path, so the assembled text has no final cap.
  - `apps/sqlite_query/handler.py:53-54,382-388` — execute-time caps `_CELL_MAX=200` / `_TOTAL_TEXT_MAX=8000` bound *stored* cell text only; the total check breaks *after* appending the overshooting row, so a single wide row can land intact, and neither cap touches column names.
  - `apps/sqlite_query/handler.py:62-80` — `_compact_result_for_tab_params()` caps persisted **row count** (20) and **query chars** (200), not cell or column width (issue #059 fix).
  - `core/agent/command_input.py:250-269` — `strip_reserved_action_keys()` strips only `agent_id` / `_tab_label` / `_app_config` and `_`-prefixed keys; a model-supplied `params.result` survives into `generate_interface()` via `open_app`.
  - `core/app/app_manager.py:1078-1112` — #041 compaction collapses any tab section above 32,000 chars to a header + `[compacted: N chars hidden]`, hiding the cause rather than bounding the field.
  - Non-duplication: #473 names only this app's `Database:` / `dbPath` **request** echo (`:488-494`) and explicitly says to leave `_compact_result_for_tab_params` unchanged; #059 (done) caps only persisted row count and query preview. No open issue names the result `columns` / cell render path or the missing final render cap.

## Problem

The renderer dumps every result column and cell with no width bound and no final truncation. Measured with the real `generate_sqlite_query_interface()` and `cl100k_base`:

| case | rendered chars | tokens/turn | longest line |
|---|---:|---:|---:|
| documented execute-shaped result, 8 columns × 200-char cells × 20 rows | 33,330 | **4,737** | 1,658 |
| `SELECT 1 AS "<4,000-char alias>"` | 8,128 | **1,043** | 4,011 |
| model-supplied `params.result`: 20 rows × 4 cells × 5,000 chars (via `open_app`) | 400,670 | **100,321** | 20,026 |

The first two cases are reachable with ordinary documented params: a query can declare an arbitrary-length column alias (`col[0]` from `cur.description` is never capped), and `_TOTAL_TEXT_MAX=8000` is checked only *after* a row has been appended, so a row whose cells collectively exceed the budget is still stored and then fully rendered. Both sit well below the 32 KB compaction threshold, so no safety net engages — the full wall of text is emitted on every context rebuild. The third case is the more severe variant: a model can open a tab with a `params.result` dict of arbitrary size (`result` is not a reserved/`_` key), and the renderer will emit all of it; above 32 KB the human sees only `[compacted: N chars hidden]`, so the size — and the fact that a single tab is monopolizing the prompt — is invisible.

This is a different field and a different mechanism from the already-filed waste issues on this app. #473's fix is to cap the `Database:` line while explicitly leaving `_compact_result_for_tab_params` alone. #059's compaction caps row *count* and query *length* and its builder note claims the renderer "renders only a subset/preview" — but it never bounded the *width* of each rendered cell or alias, and the final `join` has no cap at all. The many per-app result-row replay issues (#409/#410/#427/#443/#444/#412) all rely on an interface-level `truncate_lines`/`max_chars` guard; this renderer has none.

## Why it matters (vision link)

`VISION.md:24-26` — "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." `VISION.md:33` names "verbose interfaces, untruncated listings, duplicate context" as the waste lens. `VISION.md:22-23` requires a human to step into the agent's shoes via the simulator: a tab whose useful `Rows:`/`row_count` observability is buried under tens of thousands of token-equivalents of raw cells (or replaced by a compaction marker) is not a state a human can meaningfully observe. The fix stays inside `apps/sqlite_query/handler.py`, so it honors `VISION.md:12-15` extension-only growth with no core or `apps/_lib/` change.

## Suggested fix

App-local only; no core and no `apps/_lib/` edits (the existing `apps/_lib/output.py::truncate_text` / `truncate_lines` are importable).

1. In `generate_sqlite_query_interface`, cap every column alias before using it: cap `str(c)` at `:502` and the `col` prefix in the `pairs` loop at `:508-510` with `truncate_text(..., max_chars=120-200, marker="…")`. Leave `row_count`, `rows_omitted`, `truncated` and the compaction note intact so #059's observability is preserved.
2. Cap each cell value with `truncate_text` before `f"{col}={val!r}"` (the execute-time `_CELL_MAX=200` bounds only the stored value and is bypassed by a model-supplied `params.result`). Keep the repr-style formatting.
3. Add a final `truncate_lines(rendered, max_lines=50, max_chars=8000)` at `:537` so no input class can exceed the interface budget, with a visible truncation marker.
4. Do not change the `Database:` line (owned by #473), the execute-path caps, `_compact_result_for_tab_params` row/query counters, `config_schema`, or the manifest.

Verify by observation, not assertion (`agent.md:27-42`): in `python -m cli_service.server -s`, run a query with a 4,000-char alias and several 200-char cells, and separately open a tab with an oversized `params.result`; READ the rebuilt interface and confirm short previews plus markers, that `Rows:` / `... and N more rows` remain visible, and that a normal small query is unchanged. Run `python3 tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

