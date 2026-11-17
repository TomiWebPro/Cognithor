# [P1] `generate_interface()` performs side effects and work on render (read/write/edit/search/list/watch)

- Status: done
- Area: waste
- Found: 2026-11-16 by cognithor-audit (run #manual)
- App/core paths:
  - `apps/read_from_file/handler.py:42-80,84-86`
  - `apps/write_to_file/handler.py:30-69`
  - `apps/edit_file/handler.py:85-123`
  - `apps/list_directory/handler.py:82-115`
  - `apps/file_search/handler.py:106-167`
  - `apps/file_watch/handler.py:139-190`
  - `core/app/app_manager.py:468-470,499-577` (refresh/context rebuild triggers interface generation)

## Problem
Several apps execute real filesystem/search/write/edit operations inside `generate_interface()` when `result` is absent but params are present (e.g. read/write/edit/list/search/watch). Because `AppTabManager` refreshes interfaces during context builds/open flows, merely rendering tabs can mutate state or do expensive I/O repeatedly. This wastes tokens/work (“context rebuilt EVERY turn”) and harms observability (sim/human cannot distinguish render from action). Also `list_directory`/`file_search`/`file_watch` render truncated previews while storing full results (can still bloat stored results/past actions).

Concrete refs:
- read_from_file runs `execute_read_file` in generator: `apps/read_from_file/handler.py:66-70,73-80`
- write_to_file runs `execute_write_file` in generator: `apps/write_to_file/handler.py:54-58,62-69`
- edit_file runs `execute_edit_file` in generator: `apps/edit_file/handler.py:96-105,116-123`
- list_directory runs `execute_list_directory` in generator: `apps/list_directory/handler.py:89-93,109-115`
- file_search runs `execute_file_search` in generator: `apps/file_search/handler.py:132-139,160-167`
- file_watch runs `execute_file_watch` in generator: `apps/file_watch/handler.py:150-158,183-190`
- refresh paths: `core/app/app_manager.py:468-470,511-577`

## Why it matters (vision link)
VISION.md: “context is rebuilt every turn, so every wasted token in `generate_interface()` is paid on EVERY turn. Bloat is the enemy.” and “Every app human-drivable through the simulator…” — side effects during render blur action vs observation and can cause surprise I/O.

## Suggested fix
One session (inventive): make `generate_interface()` **pure/read-only**. Move execution into `execute()` only; `generate_interface()` should render from `params` + last `result` (or a clear “not yet run” placeholder). Add a small shared helper pattern (optionally in new `apps/_lib/`) for consistent “pending/running/result” rendering and to dedupe `_format_size`/path validation later. Also consider truncating large list/search/watch outputs in stored results or adding caps with clear “truncated” markers. Prefer app changes over core changes.

## Builder notes
- 2026-11-16: Made `generate_interface()` pure/read-only for affected apps by removing render-time execution in `apps/read_from_file/handler.py`, `apps/write_to_file/handler.py`, `apps/edit_file/handler.py`, `apps/list_directory/handler.py`, `apps/file_search/handler.py`, `apps/file_watch/handler.py`.
- Interfaces now render from provided `result` or `params["result"/"last_result"]`, otherwise show requested params + "Not executed yet..." placeholder (no filesystem/search/write/edit I/O on context rebuild/open render).
- `execute()` still performs the action and now attaches `_update_tabs` (persisting `params.result`) when `_tab_label`/`tab_label` is known, so labeled tabs can reflect last execution via existing tab-update flow. Execute results remain visible in past actions as before.
- Observed: `python3 tests/sim_observe.py` completed successfully (manifest/execute smoke incl. file_watch/edit_file flows). Targeted scripted sim observe (`PYTHONPATH=tests`, open/execute/context for `list_directory` on `apps/`) showed tab render after open as pure placeholder ("Not executed yet...") and execute returned success (entry_count 8) with results recorded in past actions/context. No `apps/_lib/` helper added in this session (separate leverage issues track that). No commit created in this session.