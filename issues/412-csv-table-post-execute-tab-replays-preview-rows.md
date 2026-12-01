# [P2] `csv_table` post-execute tab replays up to 30 preview rows every turn (~2,260 tok)

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-app-audit-b (app-usefulness audit)
- App/core paths:
  - `apps/csv_table/handler.py:26` — `_PREVIEW_ROWS = 30`
  - `apps/csv_table/handler.py:342-364` — `success_lines()` renders up to 30 rows with 24-char cells
  - `apps/csv_table/handler.py:25,374` — `_INTERFACE_LINES = 48`; `truncate_lines(text, max_lines=48, max_chars=10000)`
  - `apps/csv_table/handler.py:403-412` — `execute()` persists the whole result (including all `rows`) into `_update_tabs.params.result`
  - `core/app/app_manager.py` — `generate_interface()` re-runs on every context rebuild, so the tab text is re-paid every turn
  - Contrast: the empty tab is 36 tok (dossier), so this cost appears only after execute and persists for the life of the tab.

## Problem

A successful `csv_table` preview returns the capped rows in the execute result
once, then the tab re-sends up to 30 of the same rows on **every** subsequent
turn. The 48-line / 10,000-char cap bounds the payload but not the replay, and
the app's own manifest promises a "compact, tab-readable table" where "rows,
cells, characters and scan time are all capped so large files stay small in the
agent's context" (`manifest.py:4-9`) — a 2.2k-token tab is not small.

Measured on this checkout with `cl100k_base` and real
`execute_csv_table()` / `generate_csv_table_interface()` renders:

| Surface | Tokens | Paid |
|---|---:|---|
| Empty tab | 36 (dossier; 37 under `cl100k_base`) | until first execute |
| Tab after default 10-row, 4-col preview | **228** (547 chars, 20 lines) | **every turn** |
| Tab after `head=100, maxChars=40000`, 8 cols | **2,262** (6,843 chars, 41 lines) | **every turn** |
| Tab after `head=100, maxChars=40000`, 200-char cells | **1,608** (5,171 chars, 41 lines) | **every turn** |
| Same cases as execute result | 260 / 8,826 / 6,244 | one-shot |
| Past-action summary | 10–14 | one-shot |

Rendering at most 8 rows plus one `... (N more rows in execute result)` line
measures **209 / 653 / 513 tok** for the three cases — about **−17 / −1,606 /
−1,094 tok per turn** — with no loss of access: the full capped rows stay in the
execute result and in tab params. The large cases are reachable with documented
params, so this is a real agent-facing cost, not a synthetic worst case.

Not already filed: the dossier's issue list for this app contains only the
ReDoS/helper and security entries (#109/#208/#284/#106/#327, P0 #338). #302
flags *multi-megabyte working datasets* in `data_join`/`data_profile` tab params
and asks to "check `csv_table` for the identical pattern"; `csv_table`'s stored
result is already capped at 40 KB, so that is a different (much smaller) shape.
Peers #375/#377/#378/#389/#396/#399/#400/#408/#409 file the same tab-replay
class for other apps; this is the `csv_table` instance.

## Why it matters (vision link)

`VISION.md:24-25`: "context is rebuilt every turn, so **every wasted token in
`generate_interface()` is paid on EVERY turn**. Bloat is the enemy." One open
`csv_table` tab after a routine large preview costs ~2,260 tok/turn — about 3×
the whole 752-token app catalog — for text the agent already got in a one-shot
result. `VISION.md:33` names verbose interfaces and duplicate context as waste.
This is a pure ergonomics/token defect in an otherwise well-bounded app.

## Suggested fix

One session, app-shaped, no core or `apps/_lib/` edit:

1. In `apps/csv_table/handler.py:26`, lower `_PREVIEW_ROWS` from 30 to 8 (or
   slice `rows[:8]` in `success_lines()` at `:358`).
2. When rows are elided, append one line
   `  ... (N more rows in execute result — raise head or narrow filter)` instead
   of relying only on the generic interface-truncation marker at `:374-377`.
3. Do **not** change `_update_tabs` params (`:403-412`), the execute result, the
   `head`/`maxChars`/`maxScanRows`/`timeout_seconds` caps, the
   `File:/Delimiter:/Columns:/Rows:` metadata, error text or the empty-state
   hint (`:372`).
4. Do not touch the path guard or the regex guard — P0 #338 and #208/#284 own
   those separately.

Verify with `python3 -m pytest tests/test_apps_csv_table.py` and by rendering a
`head=100, maxChars=40000` tab: it should be ~653 tok with a 75-more-rows
marker, while the execute result still carries all 83 capped rows.

## Builder notes
post-execute tab replays 8-row preview. batch-e1 65668e6.

