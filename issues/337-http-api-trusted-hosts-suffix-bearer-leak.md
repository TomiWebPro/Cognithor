# [P1] http_api `trusted_hosts` suffix match sends the configured bearer token to model-chosen sibling subdomains

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `apps/http_api/handler.py:69-75` — `_host_matches_allowlist` matches exact host **or any `*.host` subdomain**
  - `apps/http_api/handler.py:588-597` — `same_trust_zone` reuses that suffix predicate for the credential-gated `trusted_hosts` list
  - `apps/http_api/handler.py:597-620` — `config_headers` (the configured bearer secret) are merged into outgoing headers and passed to `execute_http_api` with `trusted_origin` / `secret_headers`
  - `apps/http_api/manifest.py:108-115` — `trusted_hosts` is documented as "extra **hosts** that may also receive the configured headers", not "a domain and all of its subdomains"
  - `issues/135-http-api-config-credentials-exfiltrated-to-model-chosen-base-url.md` and `issues/184-http-api-trust-zone-scheme-port-bypass.md` (both done) — introduced and then pinned `trusted_hosts` as the operator-controlled exception

## Problem

`trusted_hosts` gates whether an operator's configured secret headers (e.g. `Authorization: Bearer …`) are attached to a call. The code validates that gate with the same suffix-matching predicate used for the *network* `allowed_hosts` allowlist:

```python
# apps/http_api/handler.py:69-75
def _host_matches_allowlist(hostname, allowed_hosts):
    ...
    return any(host == ah or host.endswith("." + ah) for ah in allowed_hosts if ah)

# apps/http_api/handler.py:588-597
trusted_hosts = _normalize_allowed_hosts(app_config.get("trusted_hosts"))
same_trust_zone = bool(configured_host) and (
    scheme == configured_scheme
    and port == configured_port
    and (effective_host == configured_host
         or _host_matches_allowlist(effective_host, trusted_hosts))   # <-- suffix
)
config_headers = _parse_config_headers(app_config.get("headers")) if same_trust_zone else {}
```

`base_url` is a model-controlled per-call parameter (`manifest.py`), while `headers`/`trusted_hosts` are operator config. With config
`base_url=https://api.example.com`, `headers={"Authorization":"Bearer SECRET"}`, `trusted_hosts="api.example.com"`, a model-chosen per-call `base_url=https://evil.api.example.com` keeps scheme `https` and port `443`, passes the suffix check, and the configured bearer token is attached and sent to the sibling subdomain. The destination guard does not help: `evil.api.example.com` is a public host and passes `_validate_destination`.

Verified read-only on this checkout with the real helpers:

```
_host_matches_allowlist('api.example.com',           {'api.example.com'}) -> True
_host_matches_allowlist('evil.api.example.com',      {'api.example.com'}) -> True   # secret attached
_host_matches_allowlist('api.example.com.evil.net',  {'api.example.com'}) -> False
_effective_origin('https://api.example.com/v1')      -> ('https','api.example.com',443)
_effective_origin('https://evil.api.example.com/v1') -> ('https','evil.api.example.com',443)
```

The manifest promises "extra **hosts**" — an explicit list — so the implementation silently widens an operator's credential boundary from named hosts to every subdomain of a named host. If the operator lists a parent/shared domain (a common setup), any attacker-controlled sibling subdomain receives the secret.

Non-duplication: #135 (done) introduced `trusted_hosts` as an explicit host exception; #184 (done) hardened the exception to require the configured scheme and port but retained this shared suffix predicate. Open #297 is about *redirect-hop* header forwarding in `fetch_url`/`feed_reader`, not the initial `same_trust_zone` calculation in `http_api`. Open #262 is `notify` cleartext, #252/#255 are API response leaks, #214 is JWT ownership — none names `trusted_hosts` subdomain widening. A grep of all Status-open issues for `trusted_hosts`/`subdomain`/`suffix match` finds only #268, which is about web_search DNS rebinding.

## Why it matters (vision link)

`VISION.md:26-27` — "Safe by default: … no secrets in code" — and `VISION.md:31` list secrets as a first-class security lens. #135 and #184 were written specifically to pin a configured credential to its trust zone; this suffix match re-opens the same exfiltration primitive to any public sibling subdomain that keeps the configured scheme and port. The fix appears closed while the credential boundary is still wider than documented.

## Suggested fix

App-shaped, one session (net dept owns `apps/http_api/`; no `core/`, `api_service/`, `endpoint/` or `apps/_lib/` edits):

1. In `apps/http_api/handler.py`, resolve `trusted_hosts` with an **exact-match** predicate (or require an explicit `*.` wildcard token to opt into subdomains). Keep `_host_matches_allowlist` unchanged for `allowed_hosts`, whose manifest documents "hostnames/domains" and where subdomain matching is intended.
2. Leave the https→http downgrade refusal, full-origin check, DNS pinning, byte/time caps, result shape and `allowed_hosts` semantics from #135/#184/#171/#174 unchanged.
3. Verify by observation in `python -m cli_service.server -s` with a local capture server: a same-origin call and an explicitly-listed `trusted_hosts` call still carry `Authorization: Bearer SECRET`; a sibling-subdomain `base_url` override receives no configured header. Read the full simulator output.

## Builder notes
Batch-C (2519dec, merged dd478df): network fix + regression test in tests/test_batch_c_network_regressions.py or flipped baseline. Targeted 75 + app-smoke green.

