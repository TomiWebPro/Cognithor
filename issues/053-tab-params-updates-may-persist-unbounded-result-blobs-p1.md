# [P1] Tab param updates can persist unbounded result blobs (no shared cap enforced)

- Status: done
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

Fix-dept run on `build/test` (synced with `origin/main`, no conflict). Second
open candidate after #015. Did not touch any fs/net-owned app dirs (the four
handlers named in the issue) — #097 established that fix runs must not edit
dept-owned app dirs — and did not touch the concurrent run's work (#102, #106).

What changed (in-scope portion of the suggested fix, step 4):
- `core/app/app_manager.py`: added `_TAB_PARAM_WARN_CHARS = 64_000` and
  `_warn_if_oversized_params(params_json, tab_id, site)`, a logging-only guard
  with no persisted-value/cap/reject behaviour change. Called at both choke
  points that funnel app-supplied params into `agent_open_apps.params` —
  `open_app()` and `update_tab_params()` (the latter now serializes once and
  reuses `params_json` for both the warning and the UPDATE). A runaway result
  blob now emits a concrete warning naming the tab, the site and the actual
  char count so audit/check jobs can spot regressions early.
- The shared *cap* helper is gate-owned `apps/_lib/`, so per the hard rule no
  `_lib/` edit was made. The needed primitive is already requested: #056
  `compact_result_for_tab_params` and #072 `request_aware_tab_params` in
  `proposals/_lib-requests.md`; the four named handlers already carry local
  shaping (`_tab_params_for_result`, `_compact_result_for_tab_params`) and
  `file_watch`'s result is bounded at source by #023/#046 caps. No new request
  was filed to avoid duplicating those open requests.
- No README.md / BATCH-QUEUE.md / `queues/` / app-dir / `apps/_lib/` edit.

Verification (observe, don't assert):
- Direct observation of the new guard: a 64,001-char payload on `tab-1`
  produced `Tab params for tab-1 (update_tab_params) exceed 64000 chars
  (64001); app result shaping should cap persisted payloads (issue #053)`;
  a short payload produced no warning.
- `python3 tests/sim_observe.py` → EXIT=0; read key lines: open→execute→READ
  context, labeled-tab `tab_in_context=True`, write→read, file_watch diff,
  fetch_url blocked by destination policy, `OBSERVE SESSION COMPLETE` — no
  exceptions, no sim/runner drift.
- `python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed (baseline:
  3 passed), no new failures.

Commit: `fix: 053-tab-params-updates-may-persist-unbounded-result-blobs-p1`
(this commit; resolve its hash with `git log --grep='^fix: 053-' --format=%H -1`).