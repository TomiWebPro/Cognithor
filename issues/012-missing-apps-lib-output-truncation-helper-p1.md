# [P1] No shared output truncation helper in `apps/_lib/` for per-turn-safe app results/interfaces

- Status: done
- Area: leverage
- Found: 2026-11-16 by cognithor-audit (run #current)
- App/core paths:
  - `apps/_lib/` (missing)
  - `apps/terminal/handler.py:21,73-91,99-115`
  - `apps/read_from_file/handler.py:9-20,64-73`
  - `apps/list_directory/handler.py:53-62,96-103`
  - `apps/file_search/handler.py:34-113,147-163`
  - `core/agent/runner.py:453-460`

## Problem
Multiple apps independently decide how (or whether) to bound large outputs, and there is no shared, reusable truncation/capping utility for keeping both interface text and persisted execute results within a per-turn budget.

Concrete refs:
- `apps/terminal/handler.py` implements a local truncation policy (`_MAX_OUTPUT_CHARS = 8000`, `_truncate_text`, timeout cap) for command output (`21,73-91,99-115`), but this logic is app-local and not reusable.
- `apps/read_from_file/handler.py` caps only the interface preview to 2000 chars (`64-73`) while `execute_read_file` still returns full `content` (`9-20`), so persistence paths can remain unbounded.
- `apps/list_directory/handler.py` and `apps/file_search/handler.py` render limited slices in interfaces (`list_directory:96-103`, `file_search:147-163`) but return full structured collections in execute results (`list_directory:53-62`, `file_search:101-113`).
- Because `core/agent/runner.py:453-460` persists full app results to past actions, each app must currently reimplement correct bounding/summary behavior to avoid bloating every rebuilt turn.

## Why it matters (vision link)
VISION.md: "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." and "Lean and fast...". A missing shared helper causes duplicated, inconsistent truncation logic across apps and makes it easy for new apps to accidentally persist oversized outputs.

## Suggested fix
One-session, app-shaped leverage improvement:
1. Create `apps/_lib/output.py` (and package init if needed) with small helpers such as `truncate_text(text, max_chars, max_lines)`, `cap_items(items, limit)` / result metadata (`returned_count`, `total_count`, `truncated`), and a helper to build compact `past_action_summary` strings with explicit omission markers.
2. Adopt the helper in the highest-bloat paths first (`terminal`, `read_from_file`, `list_directory`, `file_search`) to consistently bound interface rendering and, where appropriate, returned/persisted payload fields while preserving totals/paths/counts for observability.
3. Keep core unchanged; expose a clear, documented pattern future apps can import instead of hand-rolling limits.
4. (Inventive) Add a single "budget profile" (e.g. conservative defaults for past-action payloads vs larger caps for live interface previews) so apps can pick intent (`summary`, `preview`, `detail`) and stay within a predictable per-turn token budget by default.

## Builder notes
- Investigated current state: `apps/_lib/output.py` already exists with shared helpers (`truncate_text`, `truncate_lines`, `compact_for_past_action`) and `apps/_lib/interface.py`/`fs.py` are in place. High-bloat paths already adopt bounded behavior: `terminal` caps/validates output and persists capped stdout/stderr via tab updates; `read_from_file` returns bounded `content_preview` (no full content) with truncation metadata; `list_directory` slices/paginates entries with `returned_count`/`truncated`/`next_offset`; `file_search` caps matches/scan and persists capped matches with counts. Core unchanged.
- No code changes required for this item (issue appears already satisfied by prior work); marked done after verification.
- Observed: `python3 tests/sim_observe.py` (scripted simulator observation) completed successfully — manifests OK for core apps, open/execute flows visible for list_directory/write/read/terminal/file_watch/edit_file/fetch_url, and context/past-actions output readable as agent would see. Attempted `python3 main.py -s` per text but no `main.py` entrypoint exists in repo; simulator observation covered via `tests/sim_observe.py`. Commit: none (no file changes beyond issue status/notes).
