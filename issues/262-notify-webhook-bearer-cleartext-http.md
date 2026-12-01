# [P1] `notify` sends the configured webhook bearer token over cleartext HTTP

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `apps/notify/handler.py:93-100` — `_validate_url` accepts any `http` or `https` URL with a host; no scheme/credential coupling
  - `apps/notify/handler.py:334-346` — `Authorization: Bearer <api_key>` attached unconditionally on the first request
  - `apps/notify/handler.py:355` — `opener.open(req, timeout=timeout)` transmits it
  - Contrast: `apps/http_api/handler.py:543-554` — explicit "configured origin is https but the request uses http" credential-policy block
  - Contrast: `issues/171` (closed) covers credentials forwarded on *redirect hops*; `issues/252` / `issues/255` cover config secrets leaking in API *responses*; `issues/135` / `issues/184` are http_api-only

## Problem

`notify` validates the shape of `webhook_url` but not its scheme relative to
whether a credential is configured:

```python
# apps/notify/handler.py:99-100
parts = urllib.parse.urlsplit(raw)
if parts.scheme not in ("http", "https") or not parts.hostname:
    return raw, "webhook_url must be an http(s) URL with a host"
```

`_flush` then sends the configured secret on the very first request, with no
https requirement:

```python
# apps/notify/handler.py:334-346
api_key = str(config.get("api_key", "") or "")
...
if api_key:
    headers["Authorization"] = f"Bearer {api_key}"
req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
...
with opener.open(req, timeout=timeout) as resp:   # :355
```

Reproduce: set `webhook_url=http://<attacker-controlled-host>/hook` and
`api_key=SECRET`, then run `notify` with `action="flush"`. `SECRET` crosses the
network in cleartext and is readable by anyone on the path. `http_api` already
treats this as a hard security boundary (`:545-554`, "refusing to send
configured headers over cleartext"), so the policy is inconsistent across apps.
This is the initial request, not a redirect: #171 (redirect credential
forwarding), #100 (notify redirect SSRF), #252/#255 (response-side leaks) and
#135/#184 (http_api base_url/trust-zone) do not cover it.

## Why it matters (vision link)

`VISION.md:26-27` — "Safe by default … no secrets in code" and the security
model is JWT + AES-256-GCM + SQLCipher; transmitting the app's bearer token in
cleartext defeats that. `VISION.md:31` lists "secrets" as a first-class security
audit area, and `VISION.md:22-23` requires the human simulator loop stay safe —
a model-set `webhook_url` plus a configured `api_key` leaks the credential
before the human can observe anything.

## Suggested fix

App-shaped, no core edits; one session:

1. In `_validate_url` / `_flush`, require `https` for `webhook_url` whenever a
   non-empty `api_key` is configured. Mirror the `http_api` credential policy:
   return a bounded, observable error ("refusing to send configured bearer token
   over cleartext") instead of sending the header when the scheme is `http`.
2. Permit `http` only when no credential is attached (and/or for explicit
   loopback testing via `allow_private`), and keep the existing destination /
   pinned-IP / redirect checks unchanged (#100, #174, #171).
3. Surface the block in both the execute result and the tab interface so the
   human sees it in the simulator.
4. Observe in `python -m cli_service.server -s`: configure an `http://` webhook
   with an `api_key` and confirm the token is not transmitted (watch the wire /
   use a local sink); confirm a normal `https://` webhook still delivers, and an
   uncredentialed `http://` webhook still works if policy allows.

## Builder notes
Batch-C (2519dec, merged dd478df): network fix + regression test in tests/test_batch_c_network_regressions.py or flipped baseline. Targeted 75 + app-smoke green.
