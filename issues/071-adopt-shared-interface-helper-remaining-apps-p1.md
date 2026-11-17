# [P1] Remaining app handlers bypass shared interface helper, duplicating per-turn render logic (inventive)

- Status: open
- Area: leverage
- Found: 2026-11-17 by cognithor-audit (run #current)
- App/core paths:
  - `apps/_lib/interface.py:1-55` (shared helper exists: `app_header`, `status_open`, `build_interface`, etc.)
  - Adopted: `apps/list_directory/handler.py:68`, `apps/read_from_file/handler.py:53`, `apps/write_to_file/handler.py:38`
  - Still hand-rolled: `apps/edit_file/handler.py:81-110,113-118`
  - Still hand-rolled: `apps/fetch_url/handler.py:221-268,271-274`
  - Still hand-rolled: `apps/file_watch/handler.py:114-170,172-176`
  - Still hand-rolled: `apps/terminal/handler.py:131-174,176-180`

## Problem
Issue 050 introduced `apps/_lib/interface.py` and refactored a few representative handlers, but most app handlers still implement their own `generate_interface` scaffolding (header, open status, request/target lines, empty-state hints, error/result formatting). Each implementation repeats similar structure with slightly different wording/layout and per-app truncation/presentation choices.

Examples:
- `edit_file` manually builds `[edit_file]{label}`, status, target/error/matches/replacements lines (`apps/edit_file/handler.py:81-110`).
- `fetch_url` manually builds header/status plus URL/method/result/body preview rendering (`apps/fetch_url/handler.py:221-268`).
- `file_watch` and `terminal` each maintain custom multi-branch renderers (`apps/file_watch/handler.py:114-170`, `apps/terminal/handler.py:131-174`).

This leaves duplicated presentation logic across N apps and makes future compactness/consistency improvements require touching every handler.

## Why it matters (vision link)
`VISION.md` calls for "Leverage: missing shared helpers in `apps/_lib/` that N apps reimplement" and states "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." Expanding adoption of the shared interface helper reduces duplicated code and provides a single place to enforce lean, consistent, human-observable tab output.

## Suggested fix
Extension-only, one-session refactor (inventive optimization):
1. Extend `apps/_lib/interface.py` only as needed with small, generic primitives for common cases still hand-rolled (e.g. compact key/value lines, optional preview/section helpers) while keeping output lean.
2. Refactor at least 2 remaining handlers (good targets: `edit_file` and `fetch_url`, or `file_watch`) to use the helper for shared scaffolding without changing command/result semantics.
3. Preserve essential human-observable fields in the simulator (`python main.py -s` / app execute path): target/path/status/errors and key outcomes must remain visible, with equal or fewer tokens where safe.
4. Leave a brief docstring/example in the helper to guide future handlers; avoid core changes.

## Builder notes
(leave empty; builder fills in what it did + commit)
