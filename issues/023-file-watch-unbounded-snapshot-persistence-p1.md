# [P1] `file_watch` stores unbounded snapshots in results and tab params (context/DB bloat)

- Status: open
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
(leave empty; builder fills in what it did + commit)
