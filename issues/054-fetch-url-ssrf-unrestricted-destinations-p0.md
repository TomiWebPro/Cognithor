# [P0] fetch_url allows SSRF to internal/localhost destinations (no destination allowlist or private-range blocking)

- Status: done
- Area: security
- Found: 2026-11-16 by cognithor-audit (run #manual)
- App/core paths:
  - `apps/fetch_url/handler.py`
  - `apps/fetch_url/manifest.py`

## Problem
`fetch_url` accepts any `http`/`https` URL and performs `urllib.request.urlopen(req, timeout=...)` without restricting the destination host/IP. Scheme is validated, and bytes/timeout are capped, but there is no guard against localhost, loopback, RFC1918/link-local/metadata addresses, or DNS results that resolve to internal targets.

Concrete refs:
- `apps/fetch_url/handler.py:52-57` only checks non-empty URL and `parsed.scheme in ("http", "https")`.
- `apps/fetch_url/handler.py:66-75` builds a request with caller-supplied headers and opens the URL directly (`urllib.request.urlopen(req, timeout=timeout_seconds)`).
- `apps/fetch_url/handler.py:82-104,105-135` return status/body/headers-derived fields (including `final_url`) from the fetched response, enabling observation of internal service responses.

Example risk classes: `http://127.0.0.1:...`, `http://localhost/...`, `http://169.254.169.254/...`, or other internal hosts reachable from the runtime.

## Why it matters (vision link)
VISION.md requires "Safe by default: `terminal` jailed, network calls capped, timeouts enforced, confirmations honored, no secrets in code." and lists "unbounded network fetch" as a security concern. Allowing arbitrary destinations turns `fetch_url` into an SSRF primitive against local/internal services, which breaks the safe-by-default boundary for agent and simulator runs.

## Suggested fix
One-session, app-local hardening in `apps/fetch_url/handler.py` (no core change expected):
1. Resolve and validate destination before connect: reject hostnames/IPs that are loopback, private, link-local, multicast, unspecified, or otherwise non-public (handle IPv4/IPv6 literals and DNS results; re-check redirects/final targets if possible).
2. Default to a deny-by-default internal policy (optionally allow explicit opt-in via a narrow allowlist in app config/params, e.g. `_app_config.allowed_hosts`, if the manifest supports it) and return `success: false` with a clear policy error when blocked.
3. Keep existing timeout/byte/body-preview caps; ensure error messages do not leak sensitive internal response bodies beyond current truncation behavior.
4. Update `apps/fetch_url/manifest.py` to document the destination safety policy and verify allowed/blocked cases via `python main.py -s` / simulator execute path.

## Builder notes
- Hardened `apps/fetch_url/handler.py`: added destination validation (`_validate_destination`) that rejects non-public/localhost/loopback/private/link-local/multicast/reserved/unspecified targets for literal IPs and all DNS-resolved addresses; blocks unsafe redirect targets via custom `_SafeRedirectHandler`; re-checks final URL; returns `success: false` with clear policy error and no internal body leak on block. Added optional allowlist from `_app_config.allowed_hosts`.
- Updated `apps/fetch_url/manifest.py`: documented destination safety policy in description, added `config_schema.allowed_hosts`, and marked `status/ok/error` outputs appropriately for blocked/failed cases.
- Observed: `python3 tests/sim_observe.py` completed successfully; fetch_url in that session showed `FETCH_URL: open=opened success=False status=None ok=False body=None` and context recorded `HARNESS [fetch_url]: Fetch blocked by destination policy for http://127.0.0.1:44423/hello` with the tab visible. Also drove simulator dispatch path (open/execute/context) for `fetch_url`: open `http://localhost/` -> opened; execute blocked with `Blocked destination host/IP (not public): localhost`; context showed fetch_url tab; additional executes blocked for `http://127.0.0.1:8080/secret` and `http://169.254.169.254/latest/meta-data/`.
- One-item run: worked this open P0 issue (no queue item taken). No commit created.
