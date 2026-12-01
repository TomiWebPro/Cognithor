# [P2] html_to_text post-execute tab replays full preview + up to 40 link rows every turn (~778 tok)

- Status: done
- Area: waste
- Found: 2026-11-27 by cognithor-app-audit-b (app-usefulness audit)
- App/core paths:
  - `apps/html_to_text/handler.py:18` — `_PREVIEW_CHARS = 1200`
  - `apps/html_to_text/handler.py:230-243` — `success_lines()` renders a 1200-char text preview plus up to `max_links` (default 40) link rows, each with a full URL line
  - `apps/html_to_text/handler.py:199-203` — `_cap_lines` caps line *count* at 50, not rendered bulk, so many short rows still survive
  - `apps/html_to_text/handler.py:277-284` — `_update_tabs` persists the whole result (text + links + source_url) into tab params
  - `core/app/app_manager.py:953-1017` — `generate_interface()` re-runs on every context rebuild
  - Contrast: empty tab is 25 tok (dossier), so the cost appears only after execute and persists for the life of the tab.
  - Not already filed: dossier issues for this app are #104/#105/#245/#327 (shared helper/marker duplication) and #416 (unbounded single-URL *width* at `:219`/`:242`). None cover many-row/large-preview replay at default caps. Peers #375/#412/#427 file the same tab-replay class for other apps; this is the `html_to_text` instance.

## Problem

After a successful strip, the tab re-sends a 1200-char preview and up to 40
link rows (label + full URL) on **every** turn the tab stays open. The 50-line
cap bounds line count, not payload size, so a routine research page at documented
defaults keeps ~778 tokens of content the agent already received once in the
execute result.

Measured on this checkout with `cl100k_base` and real
`execute_html_to_text()` / `generate_html_to_text_interface()` renders:

| Surface | Tokens | Paid |
|---|---:|---|
| Empty tab | 25 (dossier; 23 bare) | until first execute |
| Post-execute tab, small test page (17 chars, 1 link) | 60 | **every turn** |
| Post-execute tab, default caps (6000-char text, 40 links) | **778** (3345 chars, 50 lines) | **every turn** |
| Execute result, same cap case | 2361 | one-shot per execute |
| Past-action summary | 17–22 | one-shot |

Rendering ~200 chars of preview and 8 links with one
`... (N more links in execute result)` marker measures **291 tok** for the cap
case — about **-487 tok/turn** — with no loss of access: the full capped text and
all 40 links stay in the execute result and in tab params. The large case is
reachable with documented defaults (`max_chars=6000`, `max_links=40`), so this is
a routine cost, not a synthetic worst case.

## Why it matters (vision link)

`VISION.md:24-25`: context is rebuilt every turn, so "every wasted token in
`generate_interface()` is paid on EVERY turn. Bloat is the enemy." `VISION.md:33`
names verbose interfaces and duplicate context as waste. One open `html_to_text`
tab after a routine fetch costs ~778 tok/turn — about the same as the entire
752-token app catalog — for content the agent already consumed in a one-shot
result. This is a pure ergonomics/token defect in an otherwise sound, well-capped
app, and the fix is app-local.

## Suggested fix

One session, app-shaped, no core or `apps/_lib/` edit:

1. In `generate_html_to_text_interface()`'s `success_lines()`
   (`apps/html_to_text/handler.py:230-243`), lower the rendered preview to ~200
   chars (`truncate_text(..., max_chars=200)` at `:230`) and show at most 8 links
   (`links[:8]` at `:239`), appending one line
   `  ... (N more links in execute result)` when links are elided.
2. Do **not** change `_update_tabs` params (`:277-284`), `execute()`, the
   `max_chars`/`max_links`/`include_links` caps, the `source_url` policy,
   metadata lines, error text, or the empty-state hint (`:251`). Do not touch the
   link href width — `#416` owns that separately.
3. Verify with `python3 -m pytest tests/test_apps_html_to_text.py` and by
   rendering a 40-link tab: it should be ~291 tok with a marker while the execute
   result still carries all 40 capped links.

## Builder notes
post-execute tab replays bounded links + preview. batch-e1 65668e6.

