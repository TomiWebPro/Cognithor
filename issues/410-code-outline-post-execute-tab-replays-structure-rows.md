# [P2] `code_outline` post-execute tab replays up to 40 symbol/import/importer rows every turn (~898 tok)

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-app-audit-b (app-usefulness audit)
- App/core paths:
  - `apps/code_outline/handler.py:20-21` — `_INTERFACE_MAX_LINES = 40`, `_INTERFACE_MAX_CHARS = 4_000`
  - `apps/code_outline/handler.py:430-470` — `success_lines()` renders up to 40 `file:line: kind name(signature)` / import / importer rows via `truncate_lines`
  - `apps/code_outline/handler.py:499-509` — `execute()` persists the full non-underscore result (all capped rows) into `_update_tabs.params.result`
  - `core/app/app_manager.py` — `generate_interface()` re-runs on every context rebuild, so the tab text is re-paid every turn
  - Contrast: empty tab is 38 tok (dossier), so this cost appears only after execute and persists for the life of the tab.

## Problem

A successful `code_outline` call returns the capped structural rows in the execute result once, then the tab re-sends the same rows on **every** subsequent turn. The 4,000-char cap bounds the payload but not the replay, and 40 rows is far more than the agent needs to see after its first observation.

Measured on this checkout with `cl100k_base` and the real `execute_code_outline()` / `generate_code_outline_interface()` (60-symbol file, 40-importer dir):

| Surface | Tokens | Paid |
|---|---:|---|
| Empty tab | 38 (dossier; 46 under `cl100k_base`) | until first execute |
| Tab after 60-symbol outline | **898** (2,745 chars, 49 lines) | **every turn** |
| Tab after 40-row importers reverse index | **561** (1,956 chars, 47 lines) | **every turn** |
| Same cases as execute result | 2,590 / 998 | one-shot |
| Past-action summary | 10 / 17 | one-shot |

Rendering at most 8 rows measures **226 tok** for the outline case and **169 tok** for importers — about **−672 / −392 tok per turn** — with no loss of access: the full capped rows stay in the one-shot execute result and in tab params.

Not already filed: the dossier's issue list for this app (130/160/166/221/245/279/327) is shared-helper/path-containment work with no tab-replay entry. #004 is a broad P1 about untruncated app results, not this app's render. Peers #375/#377/#378/#389/#396/#399/#400/#408/#409 file the same replay class for other apps; this is the `code_outline` instance.

## Why it matters (vision link)

`VISION.md:24-25`: "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." `VISION.md:33` names "verbose interfaces, untruncated listings" as Waste. One open `code_outline` tab after a routine outline costs ~898 tok/turn — comparable to the whole app catalog — for a symbol map the agent already got in a one-shot result. Pure ergonomics/token defect in an otherwise sound, well-bounded, read-only app.

## Suggested fix

One session, app-shaped, no core or `apps/_lib/` edit:

1. In `apps/code_outline/handler.py:462-469`, show at most 8 preview rows (lower `_INTERFACE_MAX_LINES` at `:20` to 8, or slice `shown` before `truncate_lines`).
2. When rows are elided, make the marker actionable: replace `... (preview truncated)` at `:469` with `... (N more rows in execute result — raise max_symbols/max_imports/max_files)` so a small model knows the next step. This line is paid only on truncated turns.
3. Do **not** change `_update_tabs` params (`:499-509`), the execute result, any caps (`_MAX_*` at `:14-19`), the metadata lines (`Mode:/Path:/Symbols:`), error text or the empty-state hint (`:478`).

Verify with `python3 -m pytest tests/test_apps_code_outline.py` and by rendering a 60-symbol tab: it should be ~226 tok with an omission marker, while the execute result still carries all 60 capped symbol rows.

## Builder notes
post-execute tab replays 8 structure rows + lever hint. batch-e1 65668e6.

