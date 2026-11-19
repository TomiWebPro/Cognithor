# [P1] notify webhook follows HTTP redirects with no destination validation (SSRF)

- Status: done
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
- Oldest still-open P0/P1 security issue: #070 was closed by the earlier
  `build/fix` run and #092 by the immediately preceding secure run (both note
  this in their Builder notes), so #100 is next in numeric order.
- App-local hardening in `apps/notify/handler.py` only: no core edits, no
  `apps/_lib/` edits, no cross-app imports (the shared net guard stays a
  separate `proposals/_lib-requests.md` request, so no dedupe/leverage issue).
- Added `_SafeRedirectHandler(allow_private)` whose `redirect_request` joins
  and re-runs `_validate_url` on every 3xx target and raises `URLError` on a
  private/loopback/link-local/non-http target. `_flush` now uses
  `build_opener(_SafeRedirectHandler(...)).open(...)` instead of the default
  `urlopen` opener, and re-validates `resp.geturl()` before reading the body.
  Denials are observable: the flush records a failed entry (`0 delivered, N
  failed`) with the policy error in `app_notify_outbox.response` and the agent
  sees it in the notify tab. Timeout and `max_body` caps are unchanged.
  Documented the guarantee in `apps/notify/manifest.py` (version 1.0.1).
- Observed via the simulator dispatch contract (`tests/app_check.dispatch` ->
  `sim_agent_service.simulator._dispatch`, the `python main.py -s` path):
  full `python3 tests/sim_observe.py` smoke passed (exit 0,
  `OBSERVE SESSION COMPLETE`, notify `delivered=1 failed=0`); a webhook whose
  302 target was non-http was not followed (`0 delivered, 1 failed`) and the
  tab showed the failure. Direct guard check: with `allow_private=False`,
  redirects to `127.0.0.1`, `169.254.169.254` and `10.0.0.5` were each blocked
  with `Webhook host resolves to a non-public address`, a benign literal public
  IP was allowed, and an end-to-end `302 -> http://127.0.0.1/secret` through
  the guarded opener was blocked (the `/secret` target was never requested).
- Commit: `fix: 100-notify-webhook-redirect-ssrf`. No other issues/apps
  created or touched.
