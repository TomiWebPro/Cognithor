# [P1] `file_watch` stores unbounded snapshots in results and tab params (context/DB bloat)

- Status: done
- Area: waste
- Found: 2026-11-16 by cognithor-audit (run #current)
- App/core paths:
  - `apps/file_watch/handler.py:23-70,88-116,187-202`
  - `apps/file_watch/handler.py:160-168` (interface preview capped, but backing data is not)
  - `core/agent/runner.py:480-487`, `sim_agent_service/simulator.py:474-480` (full result recorded to past actions)
  - `core/app/app_manager.py:428-447,607-622` (`_update_tabs` merges/stores params; rebuilt every turn)

## Problem
`execute_file_watch` builds and returns a full `snapshot` dict mapping every (possibly recursive) entry to `{type,size,mtime}` plus `changes` lists (`apps/file_watch/handler.py:94-116`). On execute it persists the entire result into tab params via `_update_tabs` (`apps/file_watch/handler.py:195-200`), and the full result is also returned/recorded as a past action by runner/simulator. `generate_interface` shows only a small preview (first 20 entries, truncated change names; lines 160-168), but the stored/returned payload remains unbounded.

Concrete risk: watching a large or recursive tree (e.g. repo, home, or broad path) produces very large snapshots that are:
- written into `agent_open_apps.params` on every run,
- serialized into past action history,
- re-read/merged on refresh (`update_tab_params` loads existing JSON params each update),
inflating DB size and token/processing cost across turns. Context is rebuilt every turn, so avoidable bloat compounds.

## Why it matters (vision link)
VISION.md: “Lean and fast: context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy.” While the rendered interface is capped, persisting unbounded snapshots in app state and action results creates systemic bloat and latency contrary to that goal. Also ties to “safe by default” in spirit: unconstrained filesystem scans can produce pathological payloads.

## Suggested fix
App-shaped, one-session fix in `apps/file_watch`:
1. **Bound stored state:** when emitting `_update_tabs` params, store a compact snapshot (e.g. only metadata needed for next diff + capped entry sample/counts) or cap entries (e.g. max N entries with `snapshot_truncated` flag) rather than the full map for huge trees.
2. **Bound returned result:** return a summarized result for past actions/context consumers (counts, change summaries, truncation flags, and a small sample) while still allowing correct diffing if feasible (e.g. keep full snapshot only in-memory not possible here, so prefer a deterministic cap/strategy and document it; alternatively store a hash/size+mtime digest per entry but cap count).
3. **Guard inputs:** enforce a reasonable max entries/snapshot size (configurable via app config if desired) and surface a clear truncation/error message in interface and result.
4. Reuse/introduce shared truncation helpers in `apps/_lib/` only if straightforward; otherwise keep localized to avoid scope creep.

## Builder notes
- Bounded what leaves `apps/file_watch` so the full result can no longer bloat tab params or past actions (context is rebuilt every turn). App-shaped fix only in `apps/file_watch/{handler,manifest}.py` — no core, `apps/_lib/`, README, BATCH-QUEUE, or queue edits.
  - `handler.py`: `_bounded_snapshot` caps the returned/stored snapshot to a deterministic sorted sample (`_MAX_RESULT_ENTRIES = 200`) and keeps real `entry_count` + `stored_entry_count` + `snapshot_truncated`; `_bounded_changes` caps each change-name list at 50 with real `change_counts` + `changes_truncated`. Original full snapshot is used in-memory for diffing (against a bounded previous sample) so additions/removals/mods beyond the stored sample are still reported; only persistence is bounded. Interface renders the truncation signals ("Entries: N (showing M, truncated)", "X of Y", "change lists capped at 50 each").
  - `manifest.py`: version 1.0.1, description and `snapshot` output doc now state the bounded-sample semantics.
- Verified by observation, not assertion: a 260-entry watch returned `snapshot` of 200 entries (`entry_count=260`, `stored_entry_count=200`, `snapshot_truncated=True`); adding one file reported `change_counts.added=61` with a 50-name capped list; 120 removals reported `change_counts.removed=120` with a 50-name capped list and `changes_truncated=True` — real totals and truncation visible in the rebuilt interface.
- `python3 tests/sim_observe.py` exit 0 (`OBSERVE SESSION COMPLETE`, no handler exceptions); `python3 -m pytest tests/test_apps_file_search.py -q` shows only the known baseline failure (`test_open_execute_and_matches` open-interface expectation) — 1 failed, 2 passed, no new failures.
- Commit: `58cda9e` — `fix: 023-file-watch-unbounded-snapshot-persistence-p1`.
