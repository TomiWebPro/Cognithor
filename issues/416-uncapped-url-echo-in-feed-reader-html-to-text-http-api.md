# [P2] Uncapped request/source URL echoes re-rendered every turn in feed_reader, html_to_text and http_api

- Status: done
- Area: waste
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `apps/feed_reader/handler.py:568-573` — `url = params.get("url") …`; `request.append(f"  Feed: {url}")` with no length cap.
  - `apps/feed_reader/handler.py:555-559` — `_cap_lines` limits line *count*, not line width, so one oversized line survives.
  - `apps/html_to_text/handler.py:216-219` — `source_url = … params.get("source_url")`; `request_lines.append(f"  Source: {source_url}")`.
  - `apps/html_to_text/handler.py:242` — link href `f"       {link.get('url', '')}"` rendered verbatim; `:199-203` `_cap_lines` is line-count only.
  - `apps/http_api/handler.py:522-526` — `request.append(f"  {method} {url}" …)` with no cap.
  - `apps/http_api/handler.py:533` — `f"  Final URL: {result['final_url']}"` (server/redirect supplied) uncapped; `:505-509` `_cap_lines` is line-count only.
  - `core/app/app_manager.py:953-1017` — `generate_interface()` re-runs for every tab on every context rebuild.
  - Contrast: `issues/274` covers request-echo caps in `web_search`, `file_search`, `memory_search`, `list_directory`, `terminal` — **not** these three apps; `issues/390` covers the same class in `fetch_url` only and explicitly says no other issue covers it; `issues/235` (done) covers feed *item* fields (feed title / link / published), not the request `url`.

## Problem

A model can open a tab with a single huge URL string; reserved-key stripping
bounds keys, not values, and none of these three handlers caps the echoed line:

```python
# apps/feed_reader/handler.py:573
request.append(f"  Feed: {url}")
# apps/html_to_text/handler.py:219,242
request_lines.append(f"  Source: {source_url}")
lines.append(f"       {link.get('url', '')}")
# apps/http_api/handler.py:526,533
request.append(f"  {method} {url}" if url else f"  {method} (no request yet)")
lines.append(f"  Final URL: {result['final_url']}")
```

A 50,000-character `url` / `source_url` / `base_url` therefore renders as one
~50,000-character line in the rebuilt tab, before *and* after execute, with no
truncation marker. The `Final URL` case is worse: a hostile redirect target
is server-controlled. Because state is tabs and never a transcript (agent.md
rule 1), the one-time string becomes a permanent per-turn cost until the tab is
closed. The global 32 KB budget (`issues/041`) only collapses the whole body
above its threshold, at which point the cause is no longer observable.

This is the same concrete defect already filed per-app in `issues/274` and
`issues/390`; these three apps are the remaining uncapped URL echoes in the
network/read family.

## Why it matters (vision link)

`VISION.md:24-25` — "every wasted token in `generate_interface()` is paid on
EVERY turn. Bloat is the enemy." `VISION.md:33` — waste includes "untruncated
listings". `VISION.md:22` — a human stepping through the simulator should see a
compact, honest request line, not a 50 KB string that compaction silently
hides. The fix is app-local (the tab renders the line), so it fits the
extension-only growth rule with no core change.

## Suggested fix

One session, app-shaped, no core or `apps/_lib/` edit (the cap helper already
exists):

1. In each of the three handlers, wrap the echoed URL with the existing
   `apps/_lib/output.py::truncate_text` at ~200 chars plus a marker, e.g.
   `request.append(f"  Feed: {truncate_text(url, max_chars=200)}")`,
   `request_lines.append(f"  Source: {truncate_text(source_url, max_chars=200)}")`,
   `request.append(f"  {method} {truncate_text(url, max_chars=200)}")`, and the
   same for `Final URL` and the html link href at `:242`.
2. Do **not** change `execute()`, the destination/redirect policy, the caps,
   error strings, `_persisted_state` or `_update_tabs` params. The full URL must
   stay available to execution; only bound what is *rendered*.
3. Verify by observation in `python -m cli_service.server -s`: open each tab
   with an oversized URL and confirm the rebuilt context shows one bounded
   request line (~200 chars) before and after execute, while the execute result
   still carries the real URL. Run the three apps' existing pytest smoke tests
   to confirm no regression.

## Builder notes
Batch-C (2519dec, merged dd478df): network fix + regression test in tests/test_batch_c_network_regressions.py or flipped baseline. Targeted 75 + app-smoke green.
