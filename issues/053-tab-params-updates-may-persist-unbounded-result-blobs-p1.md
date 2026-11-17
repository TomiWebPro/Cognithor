# [P1] Tab param updates can persist unbounded result blobs (no shared cap enforced)

- Status: open
- Area: leverage
- Found: 2026-11-16 by cognithor-audit (run #manual)
- App/core paths:
  - `apps/list_directory/handler.py` (stores full `entries` via `_update_tabs`)
  - `apps/read_from_file/handler.py` (stores large `content_preview` via `_update_tabs`)
  - `apps/file_search/handler.py` / `apps/file_watch/handler.py` (store match/snapshot-heavy results in params in practice)
  - `apps/_lib/output.py` (`compact_for_past_action` exists but not used for tab param payload shaping)
  - `core/app/app_manager.py` (persists `params` JSON verbatim)

## Problem
Several app handlers persist full execute results into tab params through `_update_tabs`, and `AppTabManager` stores that JSON without a shared size/shape guard. Some interfaces truncate what they render, but the persisted blob remains large and can accumulate across turns/tabs (bloat enemy). This is a recurring pattern not covered by a single enforceable helper for param persistence.

Concrete refs:
- `apps/list_directory/handler.py`: `_update_tabs` sets `params.result` to the full `execute_list_directory` result (including all `entries`), while the UI only shows a slice.
- `apps/read_from_file/handler.py`: persists `content_preview` up to 4KB plus metadata in `params.result`.
- `apps/_lib/output.py:compact_for_past_action` is designed for past-action compaction but is not applied to tab param updates by apps/core in the inspected paths.

## Why it matters (vision link)
VISION.md: “every wasted token in `generate_interface()` is paid on EVERY turn. Bloat is the enemy.” and “Lean and fast.” Persisted oversized params increase stored state and can drive larger regenerated interfaces/context over time; leverage is missing a shared, reusable guardrail.

## Suggested fix
One-session, leverage-focused:
1. Add a helper (e.g. `apps/_lib/result_budget.py` or extend `output.py`) to compact result dicts for **tab param persistence** with conservative caps (strings/lists) and keep keys needed for rendering (`success`, `error`, short previews, counts, `truncated` flags).
2. Adopt it in high-risk handlers (`list_directory`, `read_from_file`, `file_search`, `file_watch`) before writing `_update_tabs.params.result`.
3. Document the convention in `apps/_lib` so new apps do not persist unbounded blobs by default.
4. (Inventive) Optionally add a soft-size check/log in `AppTabManager` when persisting params above a threshold to surface regressions early (no core behavior change beyond logging).

## Builder notes
(leave empty; builder fills in what it did + commit)