# [P2] source_rank post-execute tab replays up to 12 ranked rows every turn (~547 tok)

- Status: done
- Area: waste
- Found: 2026-11-27 by cognithor-app-audit-b (app-usefulness audit)
- App/core paths:
  - `apps/source_rank/handler.py:289-295` — `_render_rows` emits two full lines per ranked row (`domain score [reasons]` + URL).
  - `apps/source_rank/handler.py:21,330-333` — `success_lines` caps at `_RANK_LINES = 25`, i.e. ~12 rows at 2 lines each; whole interface capped only at `_INTERFACE_LINES = 50`.
  - `apps/source_rank/handler.py:371-382` — `execute()` persists the full `ranked` list into the tab's `_update_tabs` params.

## Problem
After one execute, the tab re-renders the entire ranked list on every context
rebuild. `generate_source_rank_interface` stores the full `ranked` list in tab
params (`:375`) and `_render_rows` (`:289-295`) emits a score/reasons line plus a
full URL line per row, capped only at `_RANK_LINES = 25` (`:21`, `:330-333`).
The same list was already delivered once in the execute result
(`ranked` output, `:277`); the tab re-emits a copy with no new information. The
only actionable content in the tab is the `Ranked: N duplicates=` header and the
`Best:` / `Fetch:` lines, both derived from `best`.

Measured with `tiktoken cl100k_base` (same counter as `scripts/app_audit.py`):

| Scenario | Empty tab | Post-execute tab | Execute result | Past action |
|---|---:|---:|---:|---:|
| 12 distinct domains (default `max_sources=12`) | 50 | **547** (31 lines) | ~807 (one-shot) | 13 |
| same, rendered with proposed top-3 rows | 50 | 170 (13 lines) | ~807 (one-shot) | 13 |

So ~547 tokens/turn are paid indefinitely after a single rank, where the extra
rows add nothing the `Ranked: 12` header and `Best:`/`Fetch:` lines do not
already convey. `max_sources` (default 12) is the only row-count bound; raising
it to 30 still renders only ~12 rows because of the internal `_RANK_LINES`
cap, so the per-turn cost does not grow past this.

## Why it matters (vision link)
`VISION.md`: "Lean and fast: context is rebuilt every turn, so **every wasted
token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy."
A 12-row echo in a per-turn tab is exactly that; the row volume is already
summarized by the `Ranked: N` header line (`handler.py:321`).

## Why this is not a duplicate
Existing per-turn-bloat issues target other apps' mechanisms: #396
(`query_reformer` rewrites), #375 (`pdf_reader` text), #389 (`feed_reader`
items), #399 (`source_compare` rows), #410 (`code_outline` symbols), #428
(`html_to_text` links), #429 (`http_api` body), #434 (`notify` outbox). None
names `source_rank` or its `_render_rows`/`_RANK_LINES` path. The source_rank
issues already on file (#121, #151, #417) cover shared helpers and the
`max_url_chars` URL cap, not this tab rendering.

## Suggested fix
App-shaped, no core edit: in `generate_source_rank_interface`
(`apps/source_rank/handler.py:329-333`), render only the top 3 ranked rows
(`res["ranked"][:3]`) instead of up to 12 via `_RANK_LINES = 25`. Keep the
`Ranked: N duplicates=` header (`:321`), the `Best:`/`Fetch:` lines (`:318-319`)
and the `... (truncated)` marker (`:325-326`). Do **not** change `execute()`,
`ranked`, `fetch_params` or `_update_tabs` — the full list remains in the
one-shot execute result and in tab params for human inspection. Measured effect:
post-execute tab 547 → 170 tokens, saving ~377 tokens/turn. Verify by rendering
a populated tab (`12` distinct domains) and re-counting interface tokens; run
`python3 -m pytest tests/test_apps_source_rank.py -q`.

## Builder notes
post-execute tab replays top 3 ranked rows. batch-e1 65668e6.
