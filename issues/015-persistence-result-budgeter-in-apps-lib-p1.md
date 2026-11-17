# [P1] (Inventive) Add `apps/_lib` result-budget compactor to prevent oversized payloads from reaching past actions

- Status: open
- Area: leverage
- Found: 2026-11-16 by cognithor-audit (run #manual)
- App/core paths:
  - `apps/_lib/` (missing)
  - `core/agent/runner.py:453-460`
  - `sim_agent_service/simulator.py:451-480`
  - `apps/read_from_file/handler.py:9-20,84-90`
  - `apps/list_directory/handler.py:53-62,118-120`
  - `apps/file_search/handler.py:101-113,169-179`
  - `apps/file_watch/handler.py:108-136,182-195`

## Problem
App `execute()` results are serialized wholesale into past actions (`json.dumps(result)`) by runner/simulator, but apps have no shared mechanism to produce a "persistence-safe" view of large structured payloads. Each app must remember to bound fields like `content`, `entries`, `matches`, `snapshot`, etc.; omissions (or future apps) can silently bloat context on every rebuilt turn. Existing truncation is ad hoc and interface-only in several places, and related issues note missing helpers (005, 012) but not an automatic budgeter for result persistence.

Concrete refs:
- `core/agent/runner.py:453-460` and `sim_agent_service/simulator.py:451-480` persist full `result` dicts to past actions.
- `apps/read_from_file/handler.py:9-20,84-90` returns full `content`.
- `apps/list_directory/handler.py:53-62,118-120` returns full `entries`.
- `apps/file_search/handler.py:101-113,169-179` returns full `matches` list payload.
- `apps/file_watch/handler.py:108-136,182-195` returns full `snapshot` and change lists.

## Why it matters (vision link)
VISION.md: "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." and "Lean and fast...". Leveraging a shared, reusable budgeter reduces duplicated logic across apps and provides a default guardrail so new apps stay per-turn efficient.

## Suggested fix
One-session, app-shaped leverage/optimization (no core change):
1. Create `apps/_lib/__init__.py` and `apps/_lib/result_budget.py` with a helper such as `compact_result(result, *, max_str=4000, max_items=50, max_depth=4)` that (a) truncates long strings with clear markers/counts, (b) caps lists/dicts with `returned/total/truncated` metadata where safe, and (c) preserves essential keys (`success`, `error`, `path`, counts, summaries) for observability.
2. Adopt it in the highest-risk apps first (`read_from_file`, `list_directory`, `file_search`, `file_watch`) by returning compacted persistence fields (or compacting before storing in tab params) while keeping interfaces readable; ensure `past_action_summary` remains compact and informative.
3. Document the helper in a short comment/docstring so future apps import it instead of reimplementing caps.
4. (Inventive optimization) Add a "budget profile" preset (`summary|preview|detail`) and default new/updated apps to `preview` for persisted results, automatically bounding unknown large fields — a proactive guardrail nobody explicitly requested that keeps per-turn token cost predictable.

## Builder notes
(leave empty; builder fills in what it did + commit)