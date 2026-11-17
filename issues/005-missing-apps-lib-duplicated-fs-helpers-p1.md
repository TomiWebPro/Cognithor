# [P1] Missing `apps/_lib/` causes duplicated filesystem/helpers across apps

- Status: done
- Area: leverage
- Found: 2026-11-16 by cognithor-audit
- App/core paths: `apps/list_directory/handler.py:9-18`, `apps/read_from_file/handler.py:31-39`, `apps/file_search/handler.py:10-18`, `apps/file_watch/handler.py:25-73,120-176`, `apps/_lib/`

## Problem
There is no shared app helper library and multiple filesystem-oriented apps reimplement the same primitives:

- `_format_size()` is duplicated verbatim/near-verbatim in `apps/list_directory/handler.py:9-18`, `apps/read_from_file/handler.py:31-39`, and `apps/file_search/handler.py:10-18`.
- Path normalization/validation patterns are repeated (`os.path.abspath(os.path.expanduser(...))`, existence/type checks, error shaping) across `file_watch` (`25-73`), `file_search` (`51-55`), `list_directory` (`20-70`), `read_from_file` (`9-28`), etc.
- Output rendering conventions (headers, truncation markers, entry formatting) are ad-hoc per app, making behavior and token cost diverge.

This increases maintenance surface and makes consistent fixes (e.g. truncation, path safety rules) easy to miss in one app.

## Why it matters (vision link)
VISION.md: "Leverage: missing shared helpers in `apps/_lib/` that N apps reimplement." Shared, app-level utilities enable extension-only growth with consistent, lean interfaces instead of copy-pasted logic.

## Suggested fix
Concrete one-session, app-shaped fix (no core changes):
1. Create `apps/_lib/__init__.py` and a focused module such as `apps/_lib/fs.py` exporting helpers like `format_size`, `normalize_path`/`resolve_user_path`, and small error/result helpers.
2. Refactor `list_directory`, `read_from_file`, and `file_search` to import and use the shared `format_size` (and path normalization where appropriate) without changing external command/result semantics.
3. (Inventive optimization nobody asked for) Add a shared `apps/_lib/render.py` helper for consistent truncated list/text rendering (e.g. `truncate_lines`, `format_preview_block`) so apps can adopt uniform "show N, indicate M more" behavior and reduce per-turn token waste as new apps land.
4. Smoke-test each touched app via `python main.py -s` (manifest valid + one real execute/open path) per testing rules.

## Builder notes
- Added shared fs helper module `apps/_lib/fs.py` with `format_size()` and `normalize_path()` (expanduser + abspath) to consolidate duplicated size formatting/path-normalization primitives (no core changes; `apps/_lib/` already existed with `output.py`).
- Refactored `apps/list_directory/handler.py`, `apps/read_from_file/handler.py`, and `apps/file_search/handler.py` to import/use `apps._lib.fs.format_size` (removed per-app `_format_size` duplicates) while preserving external command/result semantics and interface text.
- Observed: `python3 tests/sim_observe.py` completed successfully (manifests OK, session/catalog/flows all shown). Additional observe-as-agent via sim dispatch (open/execute/context) for changed apps: `list_directory` on `apps/_lib` -> success with entries incl. `fs.py 816 B`, `output.py 2.6 KB`, `__pycache__`, `total_size_formatted 3.5 KB` and tab in context; `read_from_file` on `apps/_lib/fs.py` -> success, `size_formatted 816 B`, content preview returned; `file_search` query `fs.py` in `apps/_lib` -> 1 match `/home/tomi/Cognithor/apps/_lib/fs.py (816 B)` and tab in context. No queue item taken (open P0/P1 issue existed). No commit created in this run. No `python main.py -s` entrypoint at repo root in this checkout; exercised equivalent simulator contract via scripted dispatch and `tests/sim_observe.py`.
