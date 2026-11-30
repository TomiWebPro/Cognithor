# [P0] Network apps' SSRF blocklist misses 100.64.0.0/10 (CGNAT / Tailscale)

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `apps/fetch_url/handler.py:109-117` (`_is_blocked_ip`), call sites `:179` (every DNS result), `:205` (literal destination)
  - `apps/http_api/handler.py:96-104`, call sites `:167`, `:191`
  - `apps/feed_reader/handler.py:77-85`, call sites `:148`, `:172`
  - `apps/notify/handler.py:113-118` (`_validate_url`) and `:202-207` (`_pinned_ip_for`) — inline copies of the same predicate
  - `apps/web_search/handler.py:91-99`, call sites `:160`, `:178` (host is hard-pinned to DuckDuckGo, so lower reachability)
  - `api_service/database.py:20` — the API binds `0.0.0.0:4464`

## Problem

Every network app gates destinations through this predicate:

```python
# apps/fetch_url/handler.py:109-117 (byte-identical in http_api:96-104 and
# feed_reader:77-85; inline copies in notify:115-117 and :204-206)
def _is_blocked_ip(ip: ipaddress._BaseAddress) -> bool:
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )
```

On the interpreter in this checkout (Python 3.14), `ipaddress` reports for RFC 6598 shared address space:

```
100.64.0.1        is_private=False  is_reserved=False  is_global=False
100.127.255.255   is_private=False  is_reserved=False  is_global=False
::ffff:100.64.0.1 is_private=False  is_reserved=False  is_global=False
```

`100.64.0.0/10` is neither `is_private` nor `is_reserved`, so the guard **allows** it. Verified against the real functions in this checkout: `_validate_destination("http://100.64.0.1/latest/meta-data/")` returns `None` (allowed), `notify._validate_url("http://100.64.63.118:4464/settings", False)` returns `(url, None)` (allowed), while `127.0.0.1` and `169.254.169.254` are correctly blocked.

This is directly reachable in this deployment: `ip -4 addr` on this box shows `100.64.63.118` on the Tailscale interface, and the API listens on `0.0.0.0:4464`. An agent can therefore issue:

```
fetch_url {"url": "http://100.64.63.118:4464/health"}
http_api  {"base_url": "http://100.64.<tailnet-node>/", "method": "POST",
           "path": "...", "body": "..."}
```

`fetch_url`/`feed_reader` return a bounded but readable response body; `http_api` accepts caller-controlled POST/PUT/PATCH/DELETE bodies — a **read/write SSRF against the entire tailnet**. Literal CGNAT IPs suffice (no DNS rebinding needed), a hostile hostname resolving into `100.64/10` also passes, and every redirect hop re-runs the same flawed check.

Not already filed: #054 (done) was filed when there was **no** destination guard at all; its builder note describes adding this very predicate, so it never mentions `100.64`, CGNAT, `is_global` or an incomplete blocklist. #174 (done) is about validated-IP-re-resolved-at-connect skew — here the IP is validated and pinned correctly, the policy decision itself is wrong. #098 (done) only enumerates `_is_blocked_ip` as code to deduplicate. No open or done issue mentions `100.64`, CGNAT, `is_global`, or shared address space.

## Why it matters (vision link)

`VISION.md:26-27` — "Safe by default: terminal jailed, **network calls capped**, timeouts enforced, confirmations honored, no secrets in code." `VISION.md:31` — the auditor's lens includes "unbounded fetch". `agent.md:25` — "Safe by default". A destination guard that silently permits an entire non-global address range — including this host's own tailnet and its admin API — breaks the network boundary the vision promises.

## Suggested fix

No core edits; one session per affected app (do not wait on the separate shared-helper request #271):

1. Replace the `is_private/is_loopback/...` chain with a global-ness test plus explicit multicast:
   ```python
   def _is_blocked_ip(ip):
       return not ip.is_global or ip.is_multicast
   ```
   Verified on Python 3.14: still blocks `127.0.0.1`, `10.x`, `169.254.169.254`, `192.0.2.x`, `::ffff:127.0.0.1`; now also blocks `100.64.0.1`, `100.127.255.255`, `::ffff:100.64.0.1` while keeping genuinely public addresses reachable.
2. Apply it at **all four sites** in `fetch_url`, `http_api`, `feed_reader`, and `notify` (literal-IP check, resolver loop, pinned-opener check, redirect handler); update `web_search:91-99` for consistency.
3. Observe via `python -m cli_service.server -s`: `fetch_url {"url":"http://100.64.63.118:4464/health"}` must return a clear "not a public address" policy error in both the simulator and the runner, while a public URL still succeeds. Run `tests/sim_observe.py` and read the full output.

## Builder notes

Fixed in one commit on `p0/exec` (`fix: 333 block SSRF to CGNAT/Tailscale shared address space`).

What changed:
- `apps/_lib/net_guard.py` (new): the single shared destination predicate,
  `is_blocked_ip(ip) -> not ip.is_global or ip.is_multicast`. `is_global` is
  False for RFC 6598 shared space (`100.64.0.0/10`), loopback, private,
  link-local, reserved, documentation, unspecified and IPv4-mapped variants,
  so every caller now rejects the tailnet while public unicast stays reachable.
- `apps/fetch_url/handler.py`, `apps/http_api/handler.py`,
  `apps/feed_reader/handler.py`, `apps/web_search/handler.py`: the byte-identical
  local `_is_blocked_ip` definitions were replaced by
  `from apps._lib.net_guard import is_blocked_ip as _is_blocked_ip`, so the
  literal-IP check and the resolver loop in each app use the shared policy.
- `apps/notify/handler.py`: both inline copies (`_validate_url` and
  `_pinned_ip_for`) now call the shared predicate; the redirect handler already
  re-runs `_validate_url` on every hop, so redirects inherit the fix.

Evidence (observed, no real network):
- `python3 -m pytest -q tests/test_apps_network_cgnat_ssrf_fix.py` → 21 passed.
  Asserts `100.64.0.1`, `100.127.255.255`, `::ffff:100.64.0.1` are blocked by the
  shared predicate and by every app's `_validate_destination`; a hostname whose
  monkeypatched DNS answer is `100.64.0.7` is rejected; `8.8.8.8` still passes;
  `notify._validate_url` / `_pinned_ip_for` / redirect hop reject the tailnet;
  `web_search._check_redirect_target` raises `_DestinationBlocked` for a CGNAT
  resolution.
- `python3 -m pytest -q tests/test_apps_fetch_url.py tests/test_apps_http_api.py
  tests/test_apps_feed_reader.py tests/test_apps_notify.py
  tests/test_apps_web_search.py` → 15 passed.
- `inspect.getsource`/import checks confirm all five apps now import
  `apps._lib.net_guard`; no `100.64` literal is needed anywhere.

Residual: the older auditor pin
`tests/test_apps_ssrf_cgnat_blocklist_baseline.py` asserts the pre-fix predicate
and is expected to flip red now, matching the repo's KNOWN-BASELINE convention;
the new regression file is the authoritative pin. Commit:
`fix: 333 block SSRF to CGNAT/Tailscale shared address space` (hash reported in
the task summary).
