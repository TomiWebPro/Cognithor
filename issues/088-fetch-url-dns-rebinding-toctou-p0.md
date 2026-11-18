# [P0] fetch_url destination validation is vulnerable to DNS rebinding (TOCTOU between check and connect)

- Status: done
- Area: security
- Found: 2026-11-17 by cognithor-audit (run #current)
- App/core paths:
  - `apps/fetch_url/handler.py:85-138` (`_validate_destination` resolves hostnames via `socket.getaddrinfo` and requires all resolved IPs public)
  - `apps/fetch_url/handler.py:141-151` (`_SafeRedirectHandler.redirect_request` re-validates redirect URL string before follow)
  - `apps/fetch_url/handler.py:195-214` (performs request via `urllib.request.build_opener(...).open(req, timeout=...)`, then re-validates `resp.geturl()`)

## Problem
`fetch_url` now blocks literal/private destinations and validates DNS results, but it performs validation and connection as separate steps without pinning the validated addresses. `urllib` resolves the hostname again when opening the connection, so a hostname that returns public A/AAAA records during validation can resolve to a loopback/private/link-local/reserved address at connect time (classic DNS rebinding / TOCTOU). The same gap applies to redirect targets: the target URL is validated, but the subsequent fetch re-resolves it.

Concrete flow:
```python
# validate before connect
policy_error = _validate_destination(url, allowed_hosts)
...
opener = urllib.request.build_opener(_SafeRedirectHandler(allowed_hosts))
with opener.open(req, timeout=timeout_seconds) as resp:
    final_url = resp.geturl()
    final_policy_error = _validate_destination(final_url, allowed_hosts)  # post-hoc
```

`_validate_destination` does `socket.getaddrinfo(hostname, port, proto=socket.IPPROTO_TCP)` and rejects non-public results (`apps/fetch_url/handler.py:114-138`), but no resolved IP is bound to the actual HTTP transaction. A fast-changing or attacker-controlled DNS response can therefore pass the pre-check and still cause the runtime to connect to an internal service.

## Why it matters (vision link)
`VISION.md` requires "Safe by default: `terminal` jailed, network calls capped, timeouts enforced, confirmations honored, no secrets in code." and the auditor lens flags security issues around unbounded/unsafe network fetch behavior. A TOCTOU rebinding bypass reintroduces SSRF reachability to local/internal endpoints despite the intended destination policy, undermining the harness safety boundary for agents and humans stepping through the simulator.

## Suggested fix
App-local hardening in `apps/fetch_url/handler.py` (no core change expected), in one session:
1. Eliminate check/connect resolution skew: resolve once and connect to validated IP(s) (e.g. custom opener/connection that pins the chosen public address while preserving the original `Host`/SNI) or use a request mechanism that allows supplying/validating the resolved peer. Ensure both the initial request and every redirect hop use the same pinned-validation path.
2. If full IP pinning is impractical with stdlib-only code in one session, add a defensible mitigation: re-resolve immediately before connect via a controlled connect hook, enforce that the connected peer is public, and/or restrict to hosts with stable public resolution per policy (and document residual risk) — but prefer true pinning.
3. Keep existing scheme/timeout/max-bytes/body caps and allowlist semantics; return clear `success: false` policy errors without leaking internal response bodies when blocked.
4. Verify via the simulator execute path (`python main.py -s` / app execute) that public fetches still work and that hostnames resolving to non-public targets are rejected consistently (including redirect cases), while keeping behavior observable.

## Builder notes
Fixed in commit `fix: #088 ...` (apps/fetch_url/handler.py only).
True pinning (option 1 in the issue), not the weaker re-resolve: `_validate_`
destination` now delegates DNS to `_resolve_public_ips` (all-or-nothing public
check, unchanged messages); `execute_fetch_url` resolves once per hop and
connects with `http.client` directly to the validated IP. `Host` header and
TLS SNI carry the original hostname (`_PinnedHTTPSConnection` wraps the socket
with `server_hostname=hostname`, default CA context, so cert verification is
against the real name). Redirects are followed manually (max 5, GET/HEAD only):
each hop re-validates policy AND re-pins. urllib opener/`_SafeRedirectHandler`
removed (no behavior relied on env proxies — the old opener had no
ProxyHandler either). Result shapes unchanged (success/ok/status/final_url/
body/error/past_action_summary).
Observed via simulator (open/execute/context): real https://example.com and
http://example.com fetch 200 with body (SNI/cert path works); HEAD 200 empty;
127.0.0.1/169.254.169.254/localhost blocked by policy; allowlisted 127.0.0.1
local server fetched 200 through the pinned path; /r -> /hello redirect
followed with correct final_url; redirect to 169.254.169.254 blocked at the
redirect hop with clean policy error and no internal response leak.
