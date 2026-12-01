# [P2] web_search post-execute tab replays up to ~4.6k tokens of result rows every turn

- Status: done
- Area: waste
- Found: 2026-11-27 by cognithor-app-audit-a (app-usefulness audit)
- App/core paths:
  - `apps/web_search/handler.py:418-428` — `for i, r in enumerate(results[:10], 1)` appends each title, URL and snippet to the tab with no total render budget; the only display bound is the per-snippet `[:240]` at `:427`.
  - `apps/web_search/handler.py:28-30` — `_MAX_TITLE_CHARS=200`, `_MAX_URL_CHARS=500`, `_MAX_SNIPPET_CHARS=240` (the #090 parse caps): 10 results × up to 940 chars ≈ 9.4k chars of tab text.
  - `apps/web_search/handler.py:451-459` — `_update_tabs` stores the whole successful result (incl. every `results` row) into `params["result"]`.
  - `apps/web_search/handler.py:401-404` — `result = params.get("result") or params.get("last_result")`, so the renderer replays the stored rows on every context rebuild.
  - `core/app/app_manager.py` — `generate_interface()` runs for every tab on every context rebuild.
  - Contrast: empty tab is 26 tok (dossier); execute result is 359 tok typical / 4,646 tok worst case; past-action summary is 12 tok — both one-shot.

## Problem

After one successful search the tab renders **every** returned result in full, and
keeps doing so for as long as the tab is open. The agent already received the
exact same rows once in the execute result; the tab replay is a second,
per-turn payment. Measured on this checkout with the scanner tokenizer
(`cl100k_base`) and real `generate_web_search_interface()` renders:

| Scenario | Tab tokens | Paid |
|---|---:|---|
| Empty tab (dossier) | 26 | every turn |
| Post-execute, 5 realistic results | 291 | **every turn** |
| Post-execute, 10 results at the app's own #090 caps (200/500/240 chars) | **4,589** | **every turn** |
| Execute result (same 10 rows) | 4,646 | one-shot |
| Past-action summary | 12 | one-shot |

A normal query with short real-world snippets costs ~291 tok/turn, but a query
that returns 10 verbose rows (each at the handler's own allowed maxima) costs
~4,589 tok/turn — more than six times the whole 752-token app catalog, paid on
every turn until the tab is closed. #090 bounded *each field* and #274 bounds
the *request* echo, but nothing bounds the **number of rows rendered** or the
**total rendered size**, so the tail is unbounded in aggregate.

No existing issue covers this: #090 (done) caps persisted field lengths; #274
caps model-supplied request echoes in `web_search`; #375/#377/#378/#380/#386/
#389 are the same post-execute-replay class in *other* apps; #092/#190/#208/
#222/#268/#333 are safety. The post-execute result-row replay in `web_search`
itself is untracked.

## Why it matters (vision link)

`VISION.md:24-25` — "every wasted token in `generate_interface()` is paid on
EVERY turn. Bloat is the enemy." One open `web_search` tab can silently consume
~4.6k tokens per turn for data the agent already has in its execute result. The
fix is app-local (the tab owns the render), so it fits extension-only growth;
a human still sees a compact, honest result list in the simulator.

## Suggested fix

One session, app-shaped, no core or `apps/_lib/` edit:

1. In `apps/web_search/handler.py:418-428`, render at most the top 3 results and
   bound each rendered line with the existing `_cap_text` helper — title to
   ~80 chars, URL to ~120 chars, snippet to ~100 chars — plus one line
   `  (top 3 of N; full list in execute result)`.
2. Do **not** change `execute_web_search`, the #090 field caps, the clamps, the
   destination policy, timeouts, error strings, `_update_tabs` params, the
   execute result shape or the empty-state hint at `:434`. Keep the full rows in
   the execute result and in stored params so nothing is lost.
3. Verify in `python -m cli_service.server -s`: execute a query that returns 10
   verbose rows, confirm the tab shows 3 bounded rows plus the hint and stays
   ~460 tok on later turns, while the execute result still carries all 10 full
   rows. Run `tests/test_apps_web_search.py` to confirm no regression.

Expected: post-execute tab worst case 4,589 → ~460 tok, about **-4.1k tok/turn**;
typical 5-result tab 291 → ~287 tok (~0). The change targets the tail only.

## Builder notes
post-execute tab replays top 3 bounded results. batch-e1 65668e6.
