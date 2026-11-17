# [P1] `read_from_file` returns and persists full file contents (unbounded) causing per-turn bloat

- Status: done
- Area: waste
- Found: 2026-11-16 by cognithor-audit (run #manual)
- App/core paths:
  - `apps/read_from_file/handler.py:9-20,42-90`
  - `core/agent/runner.py:453-460,139-141`
  - `sim_agent_service/simulator.py:451-480,389-401`

## Problem
`read_from_file` loads the entire file into memory and embeds the full `content` in the execute result, while truncation is only applied in the human/agent-facing interface preview.

Concrete refs:
- `apps/read_from_file/handler.py:9-20` reads the whole file (`f.read()`) and returns `{"content": content, ...}` with no size/char cap.
- `apps/read_from_file/handler.py:64-73` truncates only the interface preview to 2000 chars, but `execute()` (`84-90`) still returns the unbounded result.
- `core/agent/runner.py:453-460` (and simulator execute path `sim_agent_service/simulator.py:451-480`) serializes the full app `result` into past actions as `json.dumps(result)`. Reading a large source/log/data file therefore injects the entire file body into history and every subsequent rebuilt context turn.

## Why it matters (vision link)
VISION.md: "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." and "Lean and fast..." Unbounded file reads persisted in results dominate token/time budgets and make simulator sessions hard to observe.

## Suggested fix
One-session, app-shaped fix (no core change required):
1. In `apps/read_from_file/handler.py`, enforce a max read/result size (e.g. cap returned `content` to a safe preview budget with `truncated`, `returned_chars`, `total_chars`/`size` metadata and a clear marker). Keep interface rendering consistent with the same cap.
2. Preserve observability: always return `path`, `size`/`size_formatted`, and truncation status so humans/agents know data was omitted.
3. Set a compact `get_action_summary`/`past_action_summary` (path + size + truncated flag) to keep past-actions informative without embedding file bodies.
4. (Inventive, optimization nobody asked for) Add simple range/window params (e.g. `offset`, `max_chars` or `start_line`/`end_line`) so the agent can page through large files across turns instead of paying a single massive read; document the new params in the manifest.

## Builder notes
- Updated `apps/read_from_file/handler.py` to return bounded `content` windows (default 4000 chars, hard cap 16000) with truncation marker and metadata: `path`, `size`/`size_formatted`, `line_count`, `char_count`, `offset`, `returned_chars`, `max_chars`, `truncated`. Interface now shows the same window/range and "Next offset" hint when truncated.
- Added paging params `offset` and `max_chars` to support reading large files across turns; updated manifest (v1.1.0) with new params/outputs/descriptions.
- Set compact `past_action_summary` (path, size, line count, window chars, truncated flag) so past actions remain informative without embedding full file bodies; stored tab params keep only bounded result fields (no unbounded content).
- Observed via `python3 tests/sim_observe.py` and `python3 main.py -s` (open/execute with paging + context) confirming bounded results and simulator/runner-compatible behavior. Commit: (uncommitted in this session).