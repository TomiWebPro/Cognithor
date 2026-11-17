# [P1] notify webhook follows HTTP redirects with no destination validation (SSRF)

- Status: open
- Area: security
- Found: 2026-11-17 by cognithor-audit (run #audit-2026-11-17)
- App/core paths:
  - `apps/notify/handler.py:94-118` (`_validate_url`, called once on the configured URL)
  - `apps/notify/handler.py:192` (one-time validation in `_flush`)
  - `apps/notify/handler.py:212,217` (`Request(...)` + `urllib.request.urlopen` with the default opener)
  - `apps/notify/handler.py:219-237,248` (response body persisted to outbox and surfaced in output)
  - Contrast: `apps/fetch_url/handler.py:141-151`, `apps/http_api/handler.py:128-137`, `apps/feed_reader/handler.py:129-138` (all re-validate redirects)

## Problem
`_flush` validates `webhook_url` once via `_validate_url` (which blocks private/loopback/link-local destinations when `allow_private=False`), then calls `urllib.request.urlopen(req, timeout=timeout)`. The default `urlopen` opener follows 301/302/303/307/308 to any host with no policy check. A configured public webhook that returns `302 → http://127.0.0.1:...` or `http://169.254.169.254/latest/meta-data/` is followed even with the default `allow_private=False`. The internal response body is stored in `app_notify_outbox.response` and rendered in `list`/`flush` output — a working SSRF-with-exfiltration path. The sibling `fetch_url`/`http_api`/`feed_reader` apps all install a `_SafeRedirectHandler`; `notify` has none.

## Why it matters (vision link)
VISION.md:26-27 "Safe by default … network calls capped"; VISION.md:31 "Security: … unbounded fetch." The destination guard is bypassable, so the "capped/safe network" promise is false for this app.

## Suggested fix
In `notify/handler.py`, add a `SafeRedirectHandler` mirroring `fetch_url/handler.py:141-151` whose `redirect_request` re-runs `_validate_url(newurl, allow_private)` and raises `urllib.error.URLError` on failure. Build an opener with `urllib.request.build_opener(handler)` and use `opener.open(req, timeout=timeout)` in `_flush`; defensively re-check `resp.geturl()` after the call. Keep the existing timeout/`max_body` caps. Verify via simulator: a normal webhook still delivers; a redirect to loopback/metadata is rejected with an observable `success:false` result. (A shared net guard is separately requested in `proposals/_lib-requests.md`; this fix stays app-shaped.)

## Builder notes
