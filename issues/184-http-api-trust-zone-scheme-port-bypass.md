# [P1] http_api trust-zone check compares hostnames only — same-host http/port override leaks the configured bearer token

- Status: open
- Area: security
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `apps/http_api/handler.py:365-372` (`same_trust_zone` compares `hostname` only)
  - `apps/http_api/handler.py:374-384` (those `config_headers` are merged into the request)
  - `apps/http_api/handler.py:119-148` (`_validate_destination`: allowlisted host returns `None` before any scheme/port check)
  - `apps/http_api/handler.py:130-131` (early allowlist return)
  - `apps/http_api/handler.py:244-247` (`opener.open` sends the assembled headers)
  - `issues/135-http-api-config-credentials-exfiltrated-to-model-chosen-base-url.md:35-48` (the shipped hostname-only fix)

## Problem

Issue #135's fix attaches the configured secret headers only when the effective
host matches the configured `base_url` host. But it compares **hostnames only**,
so a model can keep the host and change the scheme or port:

```python
# apps/http_api/handler.py:365-372
configured_host = (urlparse(app_config.get("base_url") or "").hostname or "").lower().rstrip(".")
effective_host  = (urlparse(base_url).hostname or "").lower().rstrip(".")
same_trust_zone = bool(configured_host) and (
    effective_host == configured_host
    or _host_matches_allowlist(effective_host, trusted_hosts)
)
config_headers = _parse_config_headers(app_config.get("headers")) if same_trust_zone else {}
```

The destination guard does not help: an allowlisted host short-circuits before
any scheme/port consistency check (`handler.py:130-131`), and otherwise only
requires `http`/`https` plus a public IP (`:125-148`). With per-agent config
`{"base_url":"https://api.example.com","headers":{"Authorization":"Bearer SECRET"},
"allowed_hosts":["api.example.com"]}`, a model call with
`{"base_url":"http://api.example.com:8080","path":"/"}` yields
`configured_host == effective_host == "api.example.com"` → trusted headers
attached → `Authorization: Bearer SECRET` sent in cleartext to port 8080, a
different service than the configured one.

Verified read-only on this checkout:

```
_validate_destination("https://api.example.com/v1",  {"api.example.com"}) -> None
_validate_destination("http://api.example.com:8080/v1", {"api.example.com"}) -> None
host compare: True | configured scheme=https, effective scheme=http
```

So both the trust-zone gate and the destination gate treat the downgrade as
safe. A model that has been tricked into choosing `base_url` (already
established as untrusted by #107/#135) can steal the credential.

## Why it matters (vision link)

VISION.md:27 "no secrets in code" / "safe by default" and VISION.md:31
(security/secrets lens). #135 was supposed to pin a configuration secret to its
trust zone; pinning only the hostname leaves a one-line bypass that sends the
secret in plaintext to an unrelated port. This is strictly worse than the
original finding because the fix appears to have closed it.

## Suggested fix

App-shaped, one session (net dept owns `apps/http_api/`; no core or `_lib/`
edits):

1. Make `same_trust_zone` compare the full origin triple
   `(scheme, host, effective port)` against the configured `base_url` — with
   explicit, documented exceptions only for operator-listed `trusted_hosts`.
2. Refuse `http://` whenever the configured origin is `https://`, and strip
   `Authorization` plus every configured secret header whenever scheme or port
   differs from the configured origin (even if the host matches or is
   allowlisted).
3. Keep the result shape, caps, timeout and `allowed_hosts` semantics unchanged.
   Observe via `python -m cli_service.server -s`: a normal same-origin call
   still authenticates, while an `http://`/alternate-port override returns an
   observable policy error and delivers no `Authorization` header.

Distinct from #135, whose fix is what this bypasses (different host only);
#171 (credential forwarding on cross-host *redirects*); and #174 (DNS rebinding
at connect time). None of them addresses a same-host, different-scheme/port
initial request.
