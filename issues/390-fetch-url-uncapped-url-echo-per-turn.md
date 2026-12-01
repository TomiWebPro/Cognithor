# [P2] fetch_url re-renders a model-supplied URL verbatim every turn (~12.6k tok worst case)

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-app-audit-b (app-usefulness audit)
- App/core paths:
  - `apps/fetch_url/handler.py:502-505` — `request_lines.append(f"  URL: {url}")`; the model-supplied `url` is interpolated with no length cap.
  - `apps/fetch_url/handler.py:509-510` — `out.append(f"  Final URL: {res.get('final_url')}")`; the server-supplied final URL is likewise uncapped.
  - `apps/fetch_url/handler.py:296` — `url = (url or "").strip()` is the only normalization in `execute_fetch_url`; no length bound.
  - `apps/fetch_url/handler.py:185-217` — `_validate_destination` checks scheme/host/public-IP, not URL length.
  - `apps/fetch_url/handler.py:62-64` — `_attach_tab_update` persists the full `url` / `final_url` into `params["result"]`.
  - `apps/_lib/interface.py:35-53` — `build_interface()` re-runs `generate_fetch_url_interface()` on every context rebuild, so the echoed line is re-paid every turn.
  - Contrast: empty tab is 30 tok (dossier), and a normal post-execute tab is 76-197 tok (body bounded to 800 chars by #056).

## Problem

The tab renders the requested URL as one unbounded line, both before and after execute:

```python
# apps/fetch_url/handler.py:502-505
request_lines = []
if url:
    request_lines.append(f"  URL: {url}")
...
# :509-510
if res.get("final_url") and res.get("final_url") != url:
    out.append(f"  Final URL: {res.get('final_url')}")
```

A model can open a tab with a multi-thousand-character `url` string; reserved-key
stripping bounds keys, not values, and nothing in the handler caps the echo.
Measured on this checkout with the scanner encoder (`cl100k_base`) and real
`generate_fetch_url_interface()` renders:

| Scenario | Tab tokens | Paid |
|---|---:|---|
| Empty tab (no url param) | 30 | every turn |
| Normal post-execute (800-char body) | 197 | every turn |
| Open with 50,020-char `url` | **6,289** | **every turn** |
| Post-execute, 50k `url` + 50k `final_url` | **12,559** | **every turn** |

Because state is tabs and never a transcript (agent.md rule 1), a one-time
request string becomes a permanent per-turn cost until the tab is closed. The
global 32 KB budget (#041) only collapses the whole body above that threshold,
at which point the cause is no longer observable. The body itself is already
capped to 800 persisted chars (#056); only these two URL echo lines remain open.

No existing issue covers this: #274 caps request echoes in `web_search`,
`file_search`, `memory_search`, `list_directory` and `terminal` — **not**
`fetch_url`; #321 concerns the shared `error_line()` (error strings), not the
`URL:`/`Final URL:` render path; #375/#377/#378/#380/#386/#389 are the
post-execute-replay class in other apps; #054/#088/#190/#218/#333 are safety.

## Why it matters (vision link)

`VISION.md:24-25` — "every wasted token in `generate_interface()` is paid on
EVERY turn. Bloat is the enemy." `VISION.md:22` — a human stepping through the
simulator should see a compact, honest request line, not a 50 KB string. The fix
is app-local: bound what is rendered, keep the full value in params/result for
execute, so this is extension-only growth with no core change.

## Suggested fix

One session, app-shaped, no core or `apps/_lib/` edit:

1. In `apps/fetch_url/handler.py`, wrap both echoes with the existing
   `truncate_text` helper (`apps/_lib/output.py`) at ~200 chars plus a marker:
   `request_lines.append(f"  URL: {truncate_text(url, max_chars=200)}")` (`:504`)
   and the same for `Final URL` (`:510`).
2. Do **not** change `execute()`, the clamps, caps, destination policy, redirects,
   timeouts, error strings, `_persisted_state`, `_update_tabs` params or the
   empty-state hint at `:537`. The full URL must remain available to execute.
3. Verify in `python -m cli_service.server -s`: open a tab with an oversized
   `url`, confirm the rebuilt context shows one bounded `URL:` line (~200 chars)
   before and after execute, while the execute result still carries the real URL.
   Run `tests/test_apps_fetch_url.py` to confirm no regression.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

