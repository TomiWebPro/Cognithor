# [P1] Redirect hops forward configured bearer tokens / API keys to unrelated public hosts

- Status: done
- Area: security
- Found: 2026-11-24 by cognithor-test-audit (run #audit-2026-11-24)
- App/core paths:
  - `apps/http_api/handler.py:151-160` (`_SafeRedirectHandler.redirect_request` re-validates destination but keeps request headers)
  - `apps/http_api/handler.py:245,258` (`opener.open` with configured headers attached; `_build_opener(_SafeRedirectHandler)`)
  - `apps/http_api/handler.py:360-375` (`config_headers` = trusted `Authorization`/API-key headers merged into the request)
  - `apps/notify/handler.py:121-139` (`_SafeRedirectHandler` re-validates destination but keeps request headers)
  - `apps/notify/handler.py:221-239` (`Authorization: Bearer <api_key>` attached, then `opener.open` with the redirect handler)
  - Python 3.14 stdlib: `urllib.request.HTTPRedirectHandler.redirect_request` copies every request header except `content-length`/`content-type` into the redirected `Request` (verified via `inspect.getsource` on this box)

## Problem

Both net apps attach a trusted credential to the initial request, then use a
custom redirect handler that re-checks *where* the redirect goes but never
drops *what* is sent there:

```python
# apps/notify/handler.py:230-234
headers = {"Content-Type": "application/json"}
if api_key:
    headers["Authorization"] = f"Bearer {api_key}"
req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
opener = urllib.request.build_opener(_SafeRedirectHandler(allow_private))
```

```python
# apps/http_api/handler.py:372-375, 244-245
config_headers = _parse_config_headers(app_config.get("headers")) if same_trust_zone else {}
headers = dict(config_headers)
headers.update(...call_headers...)
req = urllib.request.Request(url, data=data, headers=headers, method=method)
opener = urllib.request.build_opener(_SafeRedirectHandler(allowed_hosts))
```

The redirect guard only rejects *non-public* destinations. On Python 3.14,
`super().redirect_request(req, ...)` rebuilds the new `Request` with all of
`req.headers` minus `content-length`/`content-type` — `Authorization` survives.
So a trusted `base_url`/`webhook_url` that answers `302 Location:
https://attacker.example/collect` passes the destination policy (public IP,
no allowlist configured) and delivers the configured bearer token / `api_key`
straight to the attacker-controlled host. `http_api`'s `same_trust_zone`
check in issue #135 protects the *initial* URL against a model-chosen
`base_url`, but nothing protects subsequent hops; `notify`'s issue #100 fix
added redirect validation to stop SSRF to loopback/metadata, but a public
redirect target was (correctly for SSRF) still allowed — the credential now
rides along.

Observed by code trace with this box's stdlib: the only headers removed on a
cross-host redirect are `content-length` and `content-type`; no app handler
strips `Authorization`.

## Why it matters (vision link)

VISION.md:26-27 "Safe by default: terminal jailed, network calls capped,
timeouts enforced, confirmations honored, no secrets in code" and VISION.md:31
(auditor lens #1, security/secrets). A configuration secret protected from
model tampering on the primary request leaks through a network hop the model
or a compromised endpoint controls — strictly worse than the two already-filed
single-hop cases.

## Suggested fix

In each app's `_SafeRedirectHandler.redirect_request`, compare the redirect
target's host with the original request host (and the configured trust zone):
when they differ, strip `Authorization` and every configured secret header
before calling `super().redirect_request(...)` (rebuild the `Request` with a
sanitized header dict, or return `None` to refuse cross-host redirects). Do
this in `apps/http_api/handler.py` (net dept) and `apps/notify/handler.py`
(mem dept) independently — neither may edit the other's dir. Note this is a
separate concern from `proposals/_lib-requests.md`'s `apps/_lib/net.py`
destination guard; record a request there for a shared "safe redirect that
drops credentials on host change" helper, but do not edit `apps/_lib/`.
Observe in the simulator: a local test endpoint that 302s to a second host
must show the second host receiving no `Authorization` header in both apps.

## Builder notes

Fixed on `build/test` (newest-first tail run). In each app's
`_SafeRedirectHandler.redirect_request`, after the existing destination
re-validation and `super().redirect_request(...)`, the redirected `Request`'s
headers are filtered whenever the hop leaves the configured trust zone
(`http_api`, using `_effective_origin` and the names of configured secret
headers) or the previous hop's origin (`notify`, configured bearer `api_key`).
`Authorization`, `Proxy-Authorization`, `Cookie` and every configured secret
header are dropped before the request is followed; same-origin hops keep their
headers, and the pinned connection from #174 re-validates/re-pins the new hop.
No `apps/_lib/` edit: a shared "safe redirect that drops credentials on host
change" helper stays a gate request in `proposals/_lib-requests.md`.

Observation: with a loopback endpoint that 302s to a second host, `http_api`
sent `Authorization: Bearer SUPERSECRET` on the first hop and **none** on the
second; `notify` likewise sent the bearer token on `/hook` and none on
`/collect` (delivered=1, failed=0). The three app smokes, `tests/sim_observe.py`
(exit 0) and the parity/file-search suite (21 passed) show no new failures.
Commit: `fix: #171 strip configured credentials on cross-host redirects`.
(leave empty; builder fills in what it did + commit)
