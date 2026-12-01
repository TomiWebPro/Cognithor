# [P2] source_compare post-execute tab replays up to 27 compare rows every turn (~1.3k tok)

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-app-audit-a (app-usefulness audit)
- App/core paths:
  - `apps/source_compare/handler.py:471-479` — `success_lines()` renders `rows[:27]`, three lines per row (kind/sim/reason + A/B snippets capped at 90 chars each)
  - `apps/source_compare/handler.py:480-481` — `Next:` handoff line
  - `apps/source_compare/handler.py:493` — `truncate_lines(rendered, max_lines=50)`; with 27 rows + headers (~89 lines) it leaves ~16 full rows, so it does not bound the replay
  - `apps/source_compare/handler.py:546` — full `last_compare.rows` persisted in tab params (needed for re-execute, not for rendering)
  - `core/app/app_manager.py:1161-1175` — `interface_text` regenerated and joined into agent context on every rebuild, so the replay is paid every turn
  - Contrast: empty tab is 56 tok (dossier `_dossiers/source_compare.md`, scanner `len//4`); the cost appears only after execute

## Problem

After one `compare`, the tab re-renders the aligned statement rows on every
context rebuild. The full row set was already delivered once in the execute
result; the tab re-sends a copy with no new information while the tab stays
open. Measured on this checkout by calling the real
`execute_source_compare()` / `generate_source_compare_interface()` with a
12-sentence A/B pair (6 agree, 6 contradict) and default caps, using
`tiktoken cl100k_base` (the counter in `scripts/app_audit.py`):

| Scenario | Empty tab | Post-execute tab | Execute result | Past action |
|---|---:|---:|---:|---:|
| 12 realistic rows | 56 tok (scanner len//4) | **642 tok** (2,147 chars, 41 lines) | 989 tok | 18 tok |
| 30 rows at field caps | 56 tok (scanner len//4) | **1,328 tok** (4,657 chars, 51 lines) | ~2,300 tok | 18 tok |
| top 3 rows only | 56 tok (scanner len//4) | 205–296 tok | unchanged | 18 tok |

The 50-line cap trims only one line in the capped case: ~16 full rows survive,
each still carrying a reason and two up-to-90-char snippets. All volume
information is already in the `agree=6 contra=6 unique=0/0` digest line
(`:456-460`), so the per-turn row replay buys nothing.

No existing issue covers this. The `source_compare` items already on file are
shared-helper/drift or handoff issues: #143, #193, #201, #233, #261 (the dead
`evidence_matrix` Next-handoff), #270 (own-tab-state reader) and #287
(execute wrapper). #389 (`feed_reader`), #396 (`query_reformer`), #375, #377,
#378, #380, #386 and #392 are the same replay class in *other* apps; none
names this app's `rows[:27]` tab rendering.

## Why it matters (vision link)

`VISION.md`: "Lean and fast: context is rebuilt every turn, so **every wasted
token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy."
A 642–1,328 tok/turn echo of a one-shot result is exactly that; the app itself
is sound, tested and otherwise a good agent tool.

## Suggested fix

One session, app-shaped, no core or `apps/_lib/` edit:

1. In `apps/source_compare/handler.py` `success_lines()` (`:471-479`), select
   contradictions first and render at most 3 rows, then append one line:
   `  <N> more rows in execute result`. Keep the `A:/B:/Docs:/counts` digest
   (`:456-460`), the `Error:` line, and the `Next:` line (`:480-481`) unchanged.
   Do not take a plain `rows[:3]` — with agrees listed first it would hide the
   conflict that the `Next:` hint refers to.
2. Do **not** change `execute_source_compare()`, the execute result, the
   `_update_tabs` params, any cap/clamp, the error strings or the empty-state
   hint. The full rows remain available once in the result and durably in tab
   params.
3. Optionally expose `preview_rows` (default 3) as an admin-only config entry
   in `manifest.py` and thread it into `generate_interface()`; it costs zero
   context tokens. Not required for the fix.
4. Observe in `python -m cli_service.server -s`: open, execute the 12-row
   compare, confirm the rebuilt context tab is ~205 tok with digest + top 3
   contradicts + the "more rows" line, while the execute result still carries
   all 12 full rows and a later execute still round-trips from tab state. Run
   `python3 -m pytest tests/test_apps_source_compare.py -q`.

## Builder notes
post-execute tab replays top 3 comparison rows. batch-e1 65668e6.

