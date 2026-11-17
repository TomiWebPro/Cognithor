# [P1] list_directory returns and persists unbounded entry lists (interface truncates but result does not)

- Status: done
- Area: waste
- Found: 2026-11-16 by cognithor-audit (run #current)
- App/core paths:
  - `apps/list_directory/handler.py:20-70,73-107,118-120`
  - `core/agent/runner.py:453-460`
  - `sim_agent_service/simulator.py:451-480` (execute path records full results)

## Problem
`list_directory` caps only the rendered interface, not the structured execute result that gets persisted and replayed.

Concrete refs:
- `apps/list_directory/handler.py:20-51` collects every scanned entry into `entries` with per-entry metadata and never limits collection.
- `apps/list_directory/handler.py:53-62` returns the full `entries` array (plus counts/sizes) in the execute result.
- `apps/list_directory/handler.py:96-103` renders only the first 50 entries in the interface (`result["entries"][:50]`), but `execute()` (`118-120`) still returns the unbounded payload.
- `core/agent/runner.py:453-460` serializes the entire `result` as `json.dumps(result)` into past actions; simulator execute handling similarly persists full results. For large directories (e.g. `node_modules`, caches, broad roots), a single listing can inject a very large JSON blob into history that is paid again on every turn/context rebuild.

## Why it matters (vision link)
VISION.md: "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." and "Lean and fast..." Unbounded persisted directory listings violate the per-turn budget and make the agent/human view noisy and slow.

## Suggested fix
One-session, app-shaped fix (no core redesign):
1. In `execute_list_directory`, cap the returned `entries` list (e.g. default/max 200 or configurable param) while preserving accurate `entry_count`/`dir_count`/`file_count`/`total_size` and adding fields like `returned_count`, `truncated`, and optionally a short sample of omitted names/counts.
2. Ensure `generate_list_directory_interface` and any summaries reflect truncation consistently (and do not re-scan or materialize more than needed when rendering).
3. Return/set a compact `past_action_summary` (path + counts + truncated flag) so history stays informative without embedding the full listing.
4. (Inventive) Add simple pagination/cursor-style params (`offset`, `limit`) and show the next slice hint in the interface, letting agents/humans explore huge directories incrementally instead of paying the full cost in one turn.

## Builder notes
- Capped `list_directory` execute results to a bounded slice (default/max limit 200) with pagination params `offset`/`limit` in `apps/list_directory/handler.py` and `apps/list_directory/manifest.py`.
- Preserved full-directory counts/sizes (`entry_count`, `dir_count`, `file_count`, `total_size`) while adding `returned_count`, `truncated`, `next_offset`/`omitted_count` when applicable and compact `past_action_summary` (path + counts + returned/truncated) for history.
- Updated interface rendering to show slice range/truncation and a next-slice hint; render still only materializes from bounded result.
- Observed working: `python3 tests/sim_observe.py` completed (list_directory open/execute still returns expected entries). Also drove simulator via `sim_agent_service.simulator.simulation_main()` piped session (select agent, `open`, `execute` with `limit:3,offset:0`, `context`, `quit`) showing bounded result fields (`returned_count=3`, `truncated=true`, `next_offset=3`, summary) and tab/context hint "Next slice: run execute with offset=3 (limit=3)". No commit created in this run.
