# [P1] web_search resolves DNS for validation but re-resolves at connect — the last network app without a pinned connection

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `apps/web_search/handler.py:21` — `_SEARCH_URL = "https://lite.duckduckgo.com/lite/"`, the single fixed request target
  - `apps/web_search/handler.py:83-104` — `_ALLOWED_REDIRECT_HOSTS = {"duckduckgo.com"}` and `_host_is_allowed()`, which accepts any subdomain
  - `apps/web_search/handler.py:140-181` — `_check_redirect_target()` resolves the host with `_getaddrinfo_bounded()` and requires every address to be public (`:167-181`)
  - `apps/web_search/handler.py:184-195` — `_SafeRedirectHandler.redirect_request()` validates each redirect hop, then returns `super().redirect_request(...)` with the original hostname
  - `apps/web_search/handler.py:292-299` — `build_opener(_SafeRedirectHandler())` uses urllib's **default** HTTP/HTTPS handlers; `opener.open(req, ...)` re-resolves the hostname; final check is `_check_redirect_target(resp.geturl(), resolve=False)`; body read from the already-connected socket
  - Contrast: `apps/fetch_url/handler.py:153,219,239,258,363-374` (`_resolve_public_ips` + `_single_pinned_request` + `_PinnedHTTPSConnection`, #088) and `apps/http_api/handler.py:140,222,261,284`, `apps/feed_reader/handler.py:121,203,242,265`, `apps/notify/handler.py:138,177` (same pinned pattern ported by #174)

## Problem

Every other network app now validates a destination by resolving it once and then
connecting to the validated IP while preserving `Host`/SNI. `web_search` still uses
the check-then-re-resolve pattern that #088 and #174 eliminated elsewhere:

```python
# apps/web_search/handler.py:167-181 — validate by resolving
infos = _getaddrinfo_bounded(hostname, port)
addrs = [info[4][0] for info in infos if info[4]]
for addr in addrs:
    if _is_blocked_ip(ip_address(addr)):
        raise _DestinationBlocked(...)

# apps/web_search/handler.py:292-299 — connect with a fresh, un-pinned resolver
opener = urllib.request.build_opener(_SafeRedirectHandler())   # default handlers, no pinning
with opener.open(req, timeout=timeout_seconds) as resp:        # urllib calls getaddrinfo AGAIN
    _check_redirect_target(resp.geturl(), resolve=False)       # deliberately skips resolution
    raw = resp.read(_MAX_BODY_BYTES + 1)
```

There are two concrete holes:

1. **Initial request is never checked at all.** `_check_redirect_target()` is only
   called from the redirect handler and the post-hoc final-URL check (`:298`, with
   `resolve=False`). The `POST` to `_SEARCH_URL` at `:294` goes straight through
   urllib's default resolver with no public-IP check — a DNS record for
   `lite.duckduckgo.com` that flips to `127.0.0.1` or `169.254.169.254` sends the
   request to an internal service, and the response body is read from that socket.
2. **Redirect hops have the same TOCTOU as #174.** `_SafeRedirectHandler` validates
   the target string (including a bounded DNS lookup), then hands the *hostname*
   back to urllib, which resolves it a second time at connect. The `resolve=False`
   final check cannot detect a flip that already happened.

`_host_is_allowed()` also accepts any `*.duckduckgo.com` subdomain (`:102-104`), so a
single rebindable subdomain is enough; no model-controlled `url` is needed. The
request carries only the search query, so this is a bounded SSRF/read primitive
rather than a credential leak — hence P1, not the P0 of #174 where model-supplied
URLs and configured webhooks were directly reachable. #092 added redirect
*destination* validation without pinning (its builder notes call it a rebinding
guard); #174 explicitly pinned three apps and left `web_search` out; #190 bounds
the lookup timeout and #265 caps its daemon thread, but neither closes the
check/connect skew.

## Why it matters (vision link)

`VISION.md:26-27` requires "network calls capped" and "safe by default";
`VISION.md:31` names unbounded fetch / SSRF as a first-class audit lens. The app
manifest advertises a destination guard, but a rebindable name makes that guard
bypassable for the initial connection and on every redirect — the same primitive
#088 closed for `fetch_url`. The read is capped at `_MAX_BODY_BYTES` (`:19`), so the
impact is limited internal reconnaissance, not exhaustion.

## Suggested fix

Net dept owns `apps/web_search/` (COORDINATION.md:11), so this is app-shaped and
needs no core edit:

1. Reuse the app-local pinned pattern already present in the sibling net apps —
   `_resolve_public_ips` + a pinned `http.client.HTTPSConnection` that connects to
   the validated IP while sending the original `Host` and TLS SNI
   (`apps/http_api/handler.py:140-284` is the closest template). Do **not** edit
   `apps/_lib/` from a builder branch; if gate has landed `apps/_lib/net.py`,
   migrate instead and file a `_lib` request (COORDINATION.md:24).
2. Apply the policy to the **initial** `_SEARCH_URL` request too, not only to
   redirects, and re-pin on every `_SafeRedirectHandler` hop. Keep the existing
   timeout (`_DEFAULT_TIMEOUT`/`_MAX_TIMEOUT`), 256 KB body cap, `max_results`
   clamp, result-field caps and all result/error shapes byte-identical.
3. Tighten `_host_is_allowed()` to the exact expected host
   (`lite.duckduckgo.com`) unless a concrete redirect flow requires sibling hosts;
   if sibling hosts are required, keep the suffix match but pin every hop.
4. Observe via `python -m cli_service.server -s`: a normal search still renders
   capped results, while a staged resolver that returns a public IP on the policy
   check and `127.0.0.1` at connect is refused with an observable policy error and
   a local loopback fixture records zero requests. Run `tests/sim_observe.py` and
   read the full output.

## Builder notes
Batch-C (2519dec, merged dd478df): network fix + regression test in tests/test_batch_c_network_regressions.py or flipped baseline. Targeted 75 + app-smoke green.
