# [P2] feed_reader post-execute tab replays all feed items every turn (~977 tok)

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-app-audit-a (app-usefulness audit)
- App/core paths:
  - `apps/feed_reader/handler.py:621-625` — `_update_tabs` stores the entire result (including all `items`) in tab params
  - `apps/feed_reader/handler.py:576-592` — success branch renders every item on up to 4 lines (title/link/published/summary)
  - `apps/feed_reader/handler.py:30,555-558` — `_INTERFACE_LINES = 50` / `_cap_lines()`, which the default 10 items never reach
  - `apps/feed_reader/handler.py:26-29,392-408` — field caps (200/500/120/240 chars) bound but do not shorten the replay
  - `core/app/app_manager.py:947-955` — `update_tab_params()` + `refresh_interface()` on `_update_tabs`
  - `core/app/app_manager.py:957+` — `generate_interface()` re-runs on every context rebuild, so the tab text is re-paid every turn
  - Contrast: empty tab is 32 tok (dossier), so the cost appears only after execute.

## Problem

After a successful feed fetch, the tab renders the full numbered item list —
every item's title, link, published date and summary. That list is already in
the execute result the agent received once; the tab then re-sends it on every
subsequent turn for as long as the tab stays open. Measured on this checkout
with the scanner encoder (`cl100k_base`) and real
`generate_feed_reader_interface()` renders:

| Scenario | Empty tab | Post-execute tab | Execute result | Past action |
|---|---:|---:|---:|---:|
| 2 short items | 32 tok | 225 tok (795 chars, 16 lines) | ~230 tok | 11 tok |
| 10 typical items | 32 tok | **977 tok** (3,512 chars, 48 lines) | ~1,105 tok | 11 tok |
| 10 items, fields at caps | 32 tok | **2,318 tok** (10,069 chars, 48 lines) | ~2,400 tok | 11 tok |
| 20 items | 32 tok | ~1,003 tok (50-line cap) | ~2,200 tok | 11 tok |

With the default `max_items=10`, 40 item lines + 8 header lines = 48 lines, so
the 50-line `_cap_lines()` guard never trims anything: the *entire* feed is
replayed. A header + feed/title/count digest + top 3 items (title + link only)
+ one line `7 more items in execute result; re-run with a new url to refresh`
renders at a constant **184 tok**: about **-793 tok/turn** for the typical case
and ~-2,100 at capped fields, with no loss of information (the complete list
stays in the execute result and in tab params for re-execution).

No existing issue covers this: #235 added the *field* caps (the bytes are
bounded, but the per-turn replay remains), #210/#297/#333 are safety, #105/#271
are shared helpers, and #375/#377/#378/#380/#386 are the same replay class in
*other* apps (`pdf_reader`, `relevance_score`, `repo_map`, `run_control`,
`answer`). This is the feed_reader instance of that class.

## Why it matters (vision link)

VISION.md: "every wasted token in `generate_interface()` is paid on EVERY turn.
Bloat is the enemy." One feed_reader tab after a routine 10-item poll costs
~977 tok/turn — more than the app catalog — for a list the agent already got
once. Pure ergonomics/token defect in an otherwise sound app.

## Suggested fix

One session, app-shaped, no core or `apps/_lib/` edit:

1. In `apps/feed_reader/handler.py`, change the success branch of
   `generate_feed_reader_interface()` (`:576-592`) to render at most 3 items
   with title + link only, then append one line:
   `  <N> more items in execute result; re-run with a new url to refresh`.
   Keep the `Feed:` / `Max items:` / `Title:` / `Items: <n> (truncated)` digest
   lines and the `Error:` line (`:594-600`) unchanged.
2. Optionally expose `preview_items` (default 3) in
   `apps/feed_reader/manifest.py` `config_schema` and read it in
   `FeedReaderHandler.execute()` / pass it to `generate_interface()` so admins
   can tune this at zero context cost.
3. Do **not** change `execute()`, the execute result, `_update_tabs` params,
   the field caps, clamps, timeouts, error strings, safety policy or the
   empty-state hint at `:599`.
4. Observe in `python -m cli_service.server -s`: open, execute a 10-item feed,
   confirm the rebuilt context tab is ~184 tok and shows the digest + top 3,
   while the execute result still carries all 10 full items and a later execute
   with a new `url` still refreshes from tab state.

## Builder notes
post-execute tab replays top 3 items only. batch-e1 65668e6.

