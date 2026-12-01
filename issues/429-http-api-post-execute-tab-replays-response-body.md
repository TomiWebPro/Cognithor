# [P2] http_api post-execute tab replays the full response body every turn (~1,215 tok)

- Status: done
- Area: waste
- Found: 2026-11-27 by cognithor-app-audit-a (app-usefulness audit)
- App/core paths:
  - `apps/http_api/handler.py:23` — `_BODY_PREVIEW_CHARS = 4000` caps the *execute result* body
  - `apps/http_api/handler.py:540-545` — success branch appends every body line, `body.splitlines()[:40]`, verbatim to the tab
  - `apps/http_api/handler.py:505-508` — `_cap_lines` limits line *count* (50), not line width
  - `apps/http_api/handler.py:622-629` — `_update_tabs` persists the whole result (incl. `body`) in tab params
  - `apps/http_api/handler.py:464-479` — that same body is already returned once in the one-shot execute result
  - `core/app/app_manager.py` — `generate_interface()` re-runs on every context rebuild
  - Contrast: `issues/375` (pdf_reader), `389` (feed_reader), `400` (terminal), `409`, `410`, `412`, `414`, `427`, `428` file this exact per-app replay defect; none names `http_api` body replay.

## Problem

After a successful call, `generate_http_api_interface()` renders the response
body into the tab with no preview cap other than "first 40 lines":

```python
# apps/http_api/handler.py:540-545
body = result.get("body") or ""
if body:
    lines.append("")
    for line in body.splitlines()[:40]:
        lines.append(f"  {line}")
return join_lines(_cap_lines(lines))
```

`execute_http_api()` caps the body at `_BODY_PREVIEW_CHARS = 4000` (`:23`,
`:470-472`), so the tab can replay up to 4,000 characters / 40 lines of a
payload the agent already received once in the execute result. Tabs are
authoritative state, not a transcript, so this cost is paid on **every** context
rebuild until the tab is closed.

Measured on this checkout with the scanner encoder (`cl100k_base`) and a real
`generate_http_api_interface()` render of a realistic 3,879-char / 40-line JSON
response:

| Surface | Tokens | Paid |
|---|---:|---|
| Empty tab | 37 (dossier) | every turn |
| Post-execute tab, small body (test fixture) | 70 | every turn |
| Post-execute tab, 3,879-char / 40-line body | **1,215** (4,135 chars, 48 lines) | **every turn** |
| Execute result, same body | 1,120 | one-shot |
| Past-action summary | 17 | one-shot |
| Post-execute tab with 8-line / ~1,200-char preview (proposed) | 293 | every turn |

Capping the rendered preview at ~8 lines / ~1,200 chars keeps the
`HTTP`/`Final URL`/`Content-Type`/`Body bytes (truncated)` metadata and a short
sample, so the tab still identifies what happened, and the full body stays in
the one-shot execute result and available by re-executing. That is about
**-922 tok/turn** while the result tab stays open.

Non-duplication: #364 concerns a *model-forged* `open` result bypassing the
execute-time cap (trust boundary), not replay of a legitimate result; #416
concerns uncapped `url`/`final_url` echo lines, not the body; #053/#302 concern
*persisted* blob size, not rendered replay; #245/#263 concern shared helpers.
No open issue names `http_api` post-execute body replay.

## Why it matters (vision link)

`VISION.md:24-25` — "every wasted token in `generate_interface()` is paid on
EVERY turn. Bloat is the enemy." `VISION.md:33` lists untruncated listings as
waste. One `http_api` tab costs ~1.2k tokens per turn to re-say what a 17-token
past-action summary and the one-shot result already recorded.

## Suggested fix

One session, app-shaped, no core or `apps/_lib/` edit:

1. In `apps/http_api/handler.py`, cap only the *rendered* body in the success
   branch of `generate_http_api_interface()` (`:540-544`): use
   `truncate_text(..., max_chars≈1200)` and `splitlines()[:8]` plus an explicit
   `... (body truncated)` marker, as `pdf_reader` (#375) and `feed_reader`
   (#389) propose for their apps.
2. Leave `execute_http_api()`, the 4,000-char execute cap, `_update_tabs`
   params, destination/redirect policy, clamps, error strings and the empty-tab
   hint unchanged. Optionally expose an admin-only `preview_chars` config
   setting wired to the render cap (zero context cost).
3. Observe in `python -m cli_service.server -s`: open, execute a response with
   a 4,000-char body, confirm the tab shows metadata + a short preview (~293
   tok), the execute result still carries the full capped body, and the tab
   stays small on later turns. Run `python3 -m pytest tests/test_apps_http_api.py -q`.

## Builder notes
post-execute tab bounded to 1200ch/8 lines. batch-e1 65668e6.

