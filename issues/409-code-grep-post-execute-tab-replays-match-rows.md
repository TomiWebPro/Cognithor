# [P2] `code_grep` post-execute tab replays up to 200 match rows every turn (~724–850 tok)

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-app-audit-a (app-usefulness audit)
- App/core paths:
  - `apps/code_grep/handler.py:24` — `_INTERFACE_MAX_LINES = 40`, `_INTERFACE_MAX_CHARS = 4_000` (`:25`)
  - `apps/code_grep/handler.py:395-408` — `success_lines()` renders up to 40 `file:line: text` rows via `truncate_lines`
  - `apps/code_grep/handler.py:441-451` — `execute()` persists the full `matches` list into `_update_tabs.params.result`
  - `core/app/app_manager.py` — `generate_interface()` re-runs on every context rebuild, so the tab text is re-paid every turn
  - Contrast: empty tab is 25 tok (dossier), so this cost appears only after execute and persists for the life of the tab.

## Problem

A successful `code_grep` search returns the capped matches in the execute result once, then the tab re-sends the same rows on **every** subsequent turn. The 4,000-char cap bounds the payload but not the replay, and up to 40 rows is far more than the agent needs to see after the first observation.

Measured on this checkout with `cl100k_base` and real `execute_code_grep()` / `generate_code_grep_interface()` renders:

| Surface | Tokens | Paid |
|---|---:|---|
| Empty tab | 25 (dossier; 33 under `cl100k_base`) | until first execute |
| Tab after a 60-match search | **724** (1,735 chars, 51 lines) | **every turn** |
| Tab after a 200-match search | **850** (4,309 chars, 34 lines) | **every turn** |
| Same cases as execute result | 1,715 / 9,298 | one-shot |
| Past-action summary | 20 | one-shot |

Rendering at most 8 rows plus one `... (N more matches in execute result)` line measures **184 tok** for the 60-match case and ~110 tok at the 200-row cap — about **−536 / −740 tok per turn** — with no loss of access: the full capped rows stay in the execute result and in tab params.

Not already filed: #065 filed and fixed the same persistence shape for `file_search`; #208/#284 own the ReDoS guard and bounded-regex deadline; the dossier's issue list for this app has no tab-replay entry. Peers #375/#377/#378/#389/#396/#399/#400/#408 file the same replay class for other apps; this is the `code_grep` instance.

## Why it matters (vision link)

`VISION.md`: "every wasted token in `generate_interface()` is paid on EVERY turn. Bloat is the enemy." One open `code_grep` tab after a routine search costs ~724 tok/turn — comparable to the whole app catalog — for text the agent already got in a one-shot result. Pure ergonomics/token defect in an otherwise sound, well-bounded app.

## Suggested fix

One session, app-shaped, no core or `apps/_lib/` edit:

1. In `apps/code_grep/handler.py:395-408`, show at most 8 match rows (or lower `_INTERFACE_MAX_LINES` at `:24` to 8).
2. When rows are elided, append one line `  ... (N more matches in execute result)` in place of / alongside the generic `... (preview truncated)` at `:410`.
3. Do **not** change `_update_tabs` params (`:441-451`), the execute result, the 40/4,000-char caps on the result, the `Query:/Root:/Glob:/Matches:` metadata, error text or the empty-state hint (`:419`).
4. Bonus, same branch: when truncation is due to `match_cap`, make the marker name the lever (`raise max_matches` or `narrow file_glob`) so a small model knows the next step.

Verify with `python3 -m pytest tests/test_apps_code_grep.py` and by rendering a 60-match tab: it should be ~184 tok with a 52-more-matches marker, while the execute result still carries all 60 capped rows.

## Builder notes
post-execute tab replays 8 matches + lever hint. batch-e1 65668e6.

