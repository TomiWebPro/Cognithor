# [P0] DNS-rebinding TOCTOU survives in http_api / feed_reader / notify — validated IP is re-resolved at connect

- Status: open
- Area: security
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `apps/http_api/handler.py:229` (`_validate_destination`), `:244-247` (`build_opener` + `opener.open`), `:250` (post-hoc `final_url` re-check)
  - `apps/feed_reader/handler.py:268`, `:280-283`, `:285` (same shape)
  - `apps/notify/handler.py:192` (`_validate_url` on configured webhook), `:233-239`, `:242`
  - `apps/fetch_url/handler.py:119-150,188-205` — the correct resolve-once/connect-to-pinned-IP pattern from #088
  - `issues/098-duplicated-network-destination-validation-needs-shared-lib-helper-p1.md:54` — builder note: "#088's connection pinning stays app-specific to `fetch_url`"

## Problem

Three network apps validate a hostname by resolving it with `socket.getaddrinfo` and requiring every resolved address to be public, then hand the *original hostname* back to `urllib`, which resolves it a **second** time when it opens the connection. That check/connect skew is the exact DNS-rebinding TOCTOU that #088 fixed for `fetch_url` only:

```python
# apps/http_api/handler.py:229,244-247,250 (feed_reader:268,280-283,285 parallel)
policy_error = _validate_destination(url, allowed_hosts)   # resolves DNS; all IPs must be public
...
req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
opener = urllib.request.build_opener(_SafeRedirectHandler(allowed_hosts))
with opener.open(req, timeout=timeout_seconds) as resp:    # urllib calls getaddrinfo AGAIN here
    final_url = resp.geturl()
    final_error = _validate_destination(final_url, allowed_hosts)
    ...
    raw = resp.read(max_bytes + 1)                          # body read from the already-connected socket
```

```python
# apps/notify/handler.py:234-242
req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
opener = urllib.request.build_opener(_SafeRedirectHandler(allow_private))
with opener.open(req, timeout=timeout) as resp:
    final_url = resp.geturl()
    _, final_err = _validate_url(final_url, allow_private)  # after connect
```

A hostname that returns a public A record during validation can return `127.0.0.1` or `169.254.169.254` at connect time; the connection goes to the internal address while `Host`/SNI still name the public host. The `final_url` checks run *after* the connection is established (and, in `http_api`/`feed_reader`, after the body is read), so they cannot stop the leak. Each redirect hop repeats the same pattern: `_SafeRedirectHandler` re-validates the target string, then `urllib` re-resolves it on connect. `http_api` and `feed_reader` take a model-supplied `base_url`/`url`, so this is directly reachable; `notify` exposes it through the configured webhook. `fetch_url` already closes the hole via `_resolve_public_ips` + `_single_pinned_request` + `_PinnedHTTPSConnection` (#088), but #098's builder note explicitly left that pinning "app-specific to `fetch_url`," so these three apps were never migrated. Distinct from #054 (no destination guard at all), #088 (`fetch_url` only), #092/#100 (redirect targets only), and #171 (credential forwarding on redirects).

## Why it matters (vision link)

VISION.md:26-27 "Safe by default: `terminal` jailed, network calls capped, timeouts enforced, confirmations honored, no secrets in code"; VISION.md:31 lists unsafe network fetch as a first-class audit area. All three manifests advertise a destination guard ("blocks private/link-local ... including DNS results and redirects"), but a rebindable name makes that guard bypassable — the same P0 SSRF primitive #088 closed for `fetch_url`, still open here.

## Suggested fix

Port `fetch_url`'s resolve-once-and-connect-to-the-pinned-IP pattern (#088) to each app: resolve every hop with the copied `_resolve_public_ips`, then use an `http.client` connection to the validated IP with the original `Host` header and TLS SNI (`_PinnedHTTPSConnection`), re-pinning on every redirect hop. `http_api` and `feed_reader` are both net-owned, so one builder run can do both; `notify` is mem-owned and needs its own run. Alternatively, if gate has landed `apps/_lib/net.py`, migrate all three to its `open_safe_url`/pinning helper in the same pass (do not edit `apps/_lib/` from a builder branch — file a request in `proposals/_lib-requests.md`). Preserve timeout/byte/body caps, allowlist semantics and all result shapes. Observe via `python -m cli_service.server -s`: a normal public fetch still works, while a hostname that flips to a loopback/metadata IP (or a redirect to one) is rejected with a policy error and no internal body in the result or tab.

## Builder notes
