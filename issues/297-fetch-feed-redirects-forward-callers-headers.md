# [P1] fetch_url / feed_reader forward caller-supplied credentials across cross-origin redirects — #171 was fixed in only two of four network apps

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `apps/fetch_url/handler.py:315-320` — one `req_headers` dict is built from the model-supplied `headers` param (including any `Authorization` / `Cookie`)
  - `apps/fetch_url/handler.py:374` — `_single_pinned_request(parsed, pinned[0], method, req_headers, ...)` reuses that same dict on every hop
  - `apps/fetch_url/handler.py:395` — `current_url = urljoin(current_url, location)` changes host but `req_headers` is never rebuilt
  - `apps/fetch_url/handler.py:239-273` — `_single_pinned_request` writes every key of `req_headers` verbatim with `conn.putheader(k, v)`
  - `apps/feed_reader/handler.py:277-286` — `_SafeRedirectHandler.redirect_request` re-validates the destination, then calls `super().redirect_request(...)` with no header filtering
  - `apps/feed_reader/handler.py:400-404,408` — model-supplied `headers` (bearer token / cookie) attached to the initial request, then that redirect handler installed
  - Contrast (the correct fix): `apps/http_api/handler.py:311-322` and `apps/notify/handler.py:237-255` — both drop `authorization` / `proxy-authorization` / `cookie` when the hop leaves the trust zone, from done issue #171

## Problem

The cross-origin credential-stripping policy established by #171 was implemented only in `http_api` and `notify`. `fetch_url` and `feed_reader` still send the caller's headers to whatever public host a 302 names:

```python
# apps/fetch_url/handler.py:315-320
req_headers = {"User-Agent": "Cognithor/1.0 (+fetch_url)"}
if isinstance(headers, dict):
    for k, v in headers.items():
        ...
        req_headers[str(k)] = str(v)

# apps/fetch_url/handler.py:374,395 — same dict on the new host
status, ... = _single_pinned_request(parsed, pinned[0], method, req_headers, timeout_seconds)
...
current_url = urllib.parse.urljoin(current_url, location)
continue
```

There is no origin comparison anywhere in that loop. The destination guard (`_validate_destination`) and the per-hop DNS pinning still work — they constrain *where* the request goes, not *what accompanies it*. A trusted first hop that answers `302 Location: https://attacker.example/collect` passes the public-IP policy and receives the `Authorization: Bearer …` / `Cookie` supplied to the original fetch. `feed_reader` has the same hole through the stdlib redirect handler: `super().redirect_request` copies the request headers into the redirected `Request`, and #171's builder note confirms it was applied only to `http_api` and `notify` ("Do this in `apps/http_api/handler.py` (net dept) and `apps/notify/handler.py` (mem dept) independently").

This is a leftover of a *closed* fix, not a restatement of an open one. Open #208 (`network-redirect-unbounded-body-and-timeout`) explicitly says at its distinction line that it leaves "#171 (which credentials follow it)" unchanged; #218 is about fetch_url's time budget; #235 is about parsed feed fields. None reports header propagation. Unlike #171, these two apps have no config-based credential source (their `headers` is a model-supplied param), so the severity is slightly lower — but the harness invariant that a credential used for one origin must not be replayed to another is exactly what "safe by default" requires, and it currently holds in only half the network apps.

## Why it matters (vision link)

VISION.md:26-27 — "Safe by default: terminal jailed, network calls capped, timeouts enforced, confirmations honored, no secrets in code" and VISION.md:31 (auditor's security/secrets lens). A redirect hop is an attacker-influenced destination; replaying a live bearer token there turns a routine fetch into a credential-exfiltration primitive and defeats the destination-policy boundary the same apps otherwise enforce.

## Suggested fix

App-local, no core or `apps/_lib/` edits (gate owns `_lib/`; net dept owns both app dirs here):

1. `apps/fetch_url/handler.py`: capture the initial origin `(scheme, host, effective port)`; on each redirect, if the new origin differs, rebuild `req_headers` as `{"User-Agent": ...}` only — drop `authorization`, `proxy-authorization`, `cookie` and any caller-supplied secret before calling `_single_pinned_request`.
2. `apps/feed_reader/handler.py`: in `_SafeRedirectHandler.redirect_request`, call `super()`, then compare the new origin with the previous hop's origin and filter those header names out of `redirected.headers`, mirroring `apps/http_api/handler.py:316-322`. Same-origin hops keep their headers.
3. Observe (don't assert) via `python -m cli_service.server -s`: a local endpoint that 302s to a second host must show the second host receiving no `Authorization`/`Cookie` in both apps, while same-host redirects and ordinary fetches are unchanged. Keep destination policy, pinning, byte caps and result shapes byte-identical.

## Builder notes
Batch-C (2519dec, merged dd478df): network fix + regression test in tests/test_batch_c_network_regressions.py or flipped baseline. Targeted 75 + app-smoke green.

