# [P1] web_search failed execute leaves stale success results in the labeled tab

- Status: done
- Area: vision
- Found: 2026-11-27 by cognithor-app-audit-b (app-usefulness audit)
- App/core paths:
  - `apps/web_search/handler.py:450-451` — `tab_label = ...; if tab_label and result.get("success"):` gates `_update_tabs` on success.
  - `apps/web_search/handler.py:452-459` — the only tab-state write; no payload is emitted for `success: False`.
  - `apps/web_search/handler.py:306`, `:344-350`, `:381-387`, `:388-394` — the four `success: False` exit paths (empty query, bad HTTP status, blocked destination, generic exception).
  - `apps/web_search/handler.py:431-432` — `generate_web_search_interface` already renders `Error: ...` from a stored failed result; that branch is unreachable because failure results are never stored.
  - `apps/web_search/handler.py:401-404`, `:118-124` — the renderer replays `params["result"]` on every context rebuild, so stale rows persist every turn.
  - Contrast: `issues/061` (done) fixed this exact defect in `fetch_url` only and names no other app; open `issues/444` caps post-execute row count but does not touch failure persistence.

## Problem

```python
# apps/web_search/handler.py:450-459
tab_label = params.get("_tab_label") or params.get("tab_label")
if tab_label and result.get("success"):
    stored = {k: v for k, v in result.items() if not k.startswith("_")}
    result["_update_tabs"] = [
        {"app_id": "web_search", "tab_label": tab_label,
         "params": {"result": stored}}
    ]
return result
```

Reproduce with the offline fixture already in `tests/test_apps_web_search.py:36-61`:
open a labeled `web_search` tab and execute a successful search, so the tab shows
`Query: <first>` plus its result rows. Now execute the same labeled tab with a
query that fails (e.g. `_SEARCH_URL` pointed at the local 302-to-disallowed-host
fixture, or an empty query). `execute_web_search` returns `success: False` with
an `error`/`past_action_summary`, but because of the `and result.get("success")`
guard no `_update_tabs` operation is emitted. The rebuilt tab still shows the
**first** query and all of its successful rows, with no `Error:` line.

This is a state bug, not a wording bug: the tab is the authoritative state the
model reads on every later turn (agent.md rule 1), so the agent can cite results
from a failed search as if they answered the new query, and a human stepping
through the simulator sees the same false success. #061 already established
that a labeled tab must reflect failed outcomes for `fetch_url`; `web_search`
was left with the same shape and no issue names it.

## Why it matters (vision link)

VISION.md:22 and :35 — a human must be able to step into the agent's shoes and
see what it sees; state lives in tabs, so a tab that never records a failure is
unobservable exactly when observation matters most. VISION.md:24-25 — the stale
success rows are also paid every turn until the tab is closed. The defect is
app-local (the tab owns the render and the `_update_tabs` payload), so it fits
extension-only growth.

## Suggested fix

One session, app-shaped, no core or `apps/_lib/` edit:

1. In `apps/web_search/handler.py:450-459`, emit `_update_tabs` for every
   labeled execution outcome, not only `result.get("success")`. Keep stripping
   `_`-prefixed keys and keep the immediate `execute()` return shape
   byte-identical.
2. Store the compact observable failure fields already returned (`success`,
   `query`, `error`, `status` when present, `past_action_summary`). No body or
   result rows are produced on these paths, so the stored snapshot is ~15–25
   tokens and the existing `Error:` branch at `:431-432` renders it. Remove any
   previous success rows by replacing `params["result"]` wholesale, as success
   already does.
3. Observe via `python -m cli_service.server -s`: open a labeled tab, execute a
   success, then trigger an empty query and the local blocked-redirect fixture;
   confirm the rebuilt tab shows `Error: ...` and no old rows in both cases.
   Run `python3 -m pytest tests/test_apps_web_search.py -q` (baseline 2 passed).
   Do not change the empty-state hint at `:434` or the result-row render at
   `:418-428` (that is #444) in this fix.

## Builder notes
Batch-D (ba76b81/31af3cf, merged 2a99367): parity fix + flipped baseline or new batch-d regression test; 194+45 targeted green, sim_observe green.

