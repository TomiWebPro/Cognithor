# [P1] App handlers duplicate tab-interface boilerplate; add shared `_lib` render helper (inventive)

- Status: done
- Area: leverage
- Found: 2026-11-16 by cognithor-audit
- App/core paths:
  - `apps/list_directory/handler.py:60-67,88-104` (manual header/status/request/result/error scaffolding)
  - `apps/read_from_file/handler.py:56-62,72-91` (manual header/status/request/result/error scaffolding)
  - `apps/write_to_file/handler.py:40-46,56-63` (manual header/status/request/result/error scaffolding)
  - `apps/edit_file/handler.py:81-87,97-110` (manual header/status/request/result/error scaffolding)
  - `apps/terminal/handler.py:131-136,144-173` (manual header/status/empty-state rendering)
  - `apps/file_search/handler.py:124+` and other app handlers follow similar patterns
  - `apps/_lib/output.py`, `apps/_lib/fs.py` (existing shared helpers; no interface/header helper yet)

## Problem
Multiple app handlers hand-roll the same `generate_interface` structure: tab header with optional label, `Status: Open`, blank line, requested/target path line, "not executed yet" hint, success/error sections, and ad-hoc formatting. This duplication makes interface text verbose and inconsistent across apps, and every extra repeated line is paid on every turn because context is rebuilt from tab interfaces.

Examples (representative):
- `list_directory`: builds header/status then custom result/empty/error blocks.
- `read_from_file` / `write_to_file` / `edit_file`: each reimplements similar header + requested/target + executed/not-executed/error rendering.
- `terminal`: separate but similar header/status and empty-state messaging.

There is no shared helper in `apps/_lib/` for this common presentation logic, so fixes/improvements to leanness or consistency must be repeated app-by-app.

## Why it matters (vision link)
`VISION.md` (Leverage): "missing shared helpers in `apps/_lib/` that N apps reimplement." Also "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." A small shared interface helper enables consistent, compact renderings and makes future bloat fixes cheaper without touching core.

## Suggested fix
Inventive, extension-only improvement (one session):
1. Add a lightweight helper module in `apps/_lib/` (e.g. `apps/_lib/interface.py` or extend `apps/_lib/output.py`) providing primitives such as header construction (`[app_id] (label) {close_tab...}` is handled by core; helper should format the app line/status/spacing), common sections (requested target, "not executed yet" hint, compact error/success key-value lines), and optional truncation-friendly line joining.
2. Refactor 2-3 representative handlers (e.g. `list_directory`, `read_from_file`, `write_to_file`) to use the helper while keeping or reducing output verbosity and preserving essential observable fields.
3. Keep behavior human-observable via simulator (`python main.py -s`): tab content should remain clear and functionally equivalent (or leaner) after refactor; no protocol/command changes.
4. Document the helper briefly via docstring so future app handlers can adopt it instead of copying boilerplate.

## Builder notes
- Added shared `apps/_lib/interface.py` with docstring and primitives: `app_header`, `status_open`, `not_executed`, `error_line`, `join_lines`, and `build_interface(...)` to render common header/status/request/result/empty/error tab structure (close tag remains core-managed).
- Refactored representative handlers to use the helper while preserving essential observable fields/messages: `apps/list_directory/handler.py`, `apps/read_from_file/handler.py`, `apps/write_to_file/handler.py`.
- Observed: `python3 -m py_compile apps/_lib/interface.py apps/list_directory/handler.py apps/read_from_file/handler.py apps/write_to_file/handler.py` OK. `python3 tests/sim_observe.py` completed successfully (full scripted observe-as-agent session; includes open/execute/context flows for list_directory/write_to_file/terminal/file_watch/edit_file/fetch_url tabs).
- Attempted additional scripted `sim_agent_service.simulator._dispatch` drive (temp db, open/execute/context for changed apps) to mirror `main.py -s`; in that isolated temp setup execute was gated by per-agent app install/enable state, but tab `generate_interface` output for opened list_directory/read_from_file tabs rendered correctly with the refactored helper (header/status/request/not-executed lines).
- No queue item taken (open P1 issue existed). No commit created in this run. No new/changed app manifest/handler beyond existing apps refactor, so `tests/sim_observe.py` transcript not extended.
