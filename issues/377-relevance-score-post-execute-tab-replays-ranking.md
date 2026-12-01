# [P2] relevance_score post-execute tab replays up to ~990 tokens of ranked rows every turn

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-app-audit-a (app-usefulness audit)
- App/core paths:
  - `apps/relevance_score/handler.py:312-322` — `_render_rows()` emits one row line plus a `url:` line for each of up to 27 rows
  - `apps/relevance_score/handler.py:350-358` — `success_lines()` calls `_render_rows()` on every post-execute render and adds `Fetch:`
  - `apps/relevance_score/handler.py:343-344` — `request_lines` already carries the `Goal/Scored/Top/Low` digest
  - `apps/relevance_score/handler.py:370` — `truncate_lines(rendered, max_lines=50)` caps the replay at ~990 tok, not at a useful preview
  - `apps/relevance_score/handler.py:35-36` — `_ROW_LINES = 27`, `_INTERFACE_LINES = 50`
  - `core/app/app_manager.py` — `generate_interface()` re-runs on every context rebuild, so the tab text is re-paid every turn

## Problem

After a successful score, the tab renders the full ranked listing (up to 27
rows × 2 lines with URLs). That listing is already in the execute result the
agent received once; the tab then re-sends it on every subsequent turn for as
long as the tab stays open. Measured on this checkout with the scanner encoder
`cl100k_base` and real handler renders:

| Scenario | Empty tab | Post-execute tab | Execute result | Past action |
|---|---:|---:|---:|---:|
| 1 candidate | 79 tok | 108 tok | 419 tok | 18 tok |
| 4 candidates | 79 tok | 231 tok | 917 tok | 18 tok |
| 10 candidates | 79 tok | **477 tok** | 1,913 tok | 18 tok |
| 40 candidates (caps) | 79 tok | **990 tok** (50-line cap) | 6,893 tok | 18 tok |

A header + top pick + `Fetch:` + one "full ranking in execute result" line
renders at a constant **90 tok** in all four scenarios: about **-387 tok/turn**
at 10 candidates and **-900 tok/turn** at cap, with no loss of information (the
full rows stay in the execute result and in tab params for re-scoring).

This is not #375 (same class, different app: `pdf_reader` text preview), #376
(`recipe_book` top-level state echo in the execute result), #240 (tab state
truncated into invalid JSON), #121/#233/#201 (shared helpers) or #053/#056
(persisted blob size). No issue covers this app's post-execute interface.

## Why it matters (vision link)

VISION.md:24-25: "every wasted token in `generate_interface()` is paid on
EVERY turn. Bloat is the enemy." One relevance_score tab after a typical 10-
candidate research step costs ~477 tok/turn, more than the entire 79-token
empty tab and comparable to the app catalog — for data already delivered once.
This is a pure ergonomics/token defect in an otherwise sound, offline app.

## Suggested fix

One session, app-shaped, no core or `apps/_lib/` edit:

1. In `apps/relevance_score/handler.py`, change `success_lines()` (`:350-358`)
   so it no longer calls `_render_rows()` for the success body. Keep the
   `Goal/Scored/Top/Low` digest in `request_lines` (`:343-344`), keep
   `Fetch:` (`:354-357`) and the `Error:` line (`:352-353`), and add one line:
   "full ranking in execute result; re-run with a new goal to re-score".
   Leave `_render_rows()` in place only if another caller needs it.
2. Do **not** change `execute()`, the execute result, `_update_tabs`, caps,
   `config_schema`, error strings, or the empty-state hint at `:366-368`.
3. Verify by observation in `python -m cli_service.server -s`: open the app,
   execute with 10 candidates, confirm the rebuilt context tab is ~90 tok and
   shows top/fetch, while the execute result still carries all 10 ranked rows
   and a later execute with only a new `goal` still re-scores from tab state.

## Builder notes
post-execute tab shows digest + marker instead of full ranking. batch-e1 65668e6.

