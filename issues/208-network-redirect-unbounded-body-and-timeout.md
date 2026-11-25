# [P1] Redirect responses are read unbounded and every hop gets a fresh timeout in http_api / feed_reader / notify / web_search

- Status: done
- Area: security
- Found: 2026-11-24 by cognithor-test-audit (run #audit-2026-11-24)
- App/core paths:
  - `apps/http_api/handler.py:151-160` (`_SafeRedirectHandler.redirect_request` re-validates the target then calls `super()`), `:247` (`opener.open(..., timeout=timeout_seconds)`), `:258` (`resp.read(max_bytes + 1)` — cap applied only to the final body)
  - `apps/feed_reader/handler.py:152-161`, `:283`, `:292` — same shape
  - `apps/notify/handler.py:84-102`, `:197`, `:203` — same shape; `:176-178` flushes up to 20 queued messages per call
  - `apps/web_search/handler.py:151-162` (this app does cap the hop count at `_MAX_REDIRECTS`), `:261`, `:266` — still reads every 3xx body unbounded
  - CPython stdlib `urllib.request.HTTPRedirectHandler.http_error_302` (lines 715, 718 on this box): `fp.read()` with no size argument, then `self.parent.open(new, timeout=req.timeout)`; `max_repeats = 4`, `max_redirections = 10`
  - Contrast: `apps/fetch_url/handler.py:292,361` uses its own bounded redirect loop (never delegates to the stdlib redirect handler)

## Problem

All four apps attach a trusted credential or a model-chosen request to a urllib opener with a custom redirect handler that validates *where* the next hop goes, then hands control back to the stdlib:

```python
# apps/http_api/handler.py:155-160 (byte-identical in feed_reader:156-161, notify:97-102)
def redirect_request(self, req, fp, code, msg, headers, newurl):
    newurl = urllib.parse.urljoin(req.full_url, newurl)
    err = _validate_destination(newurl, self.allowed_hosts)
    if err:
        raise urllib.error.URLError(err)
    return super().redirect_request(req, fp, code, msg, headers, newurl)
```

The byte cap is applied only after the redirect chain has finished (`http_api:258`, `feed_reader:292`, `notify:203`, `web_search:266`). But the stdlib's `http_error_302` drains each intermediate response with an unbounded `fp.read()` before following the `Location`, and `OpenerDirector.open()` stamps the original timeout onto each new request, so every hop gets a **fresh full timeout** rather than a share of the caller's budget.

Verified on current `main` by instrumenting `http.client.HTTPResponse.read` and serving a local `302` whose body is 2 MiB:

```
execute_http_api(..., max_bytes=64, allowed_hosts={"127.0.0.1"})
  -> status=200, body='ok'
  read calls (amt, status): [(None, 302), (65, 200)]     # 2 MiB 3xx body read in full
```

The same trace reproduces for `feed_reader` (`[(None, 302), (65, 200)]`) and `notify` (`[(None, 302), (81, 200)]`). A malicious or compromised endpoint can return an arbitrarily large or endless-chunked 3xx body and exhaust the agent process while the app advertises a size cap. Separately, a chain of distinct self-generated 302s produced **11 HTTP requests** for a single `execute` call (stdlib `max_redirections = 10`); with `timeout_seconds=30` one call can occupy roughly 5.5 minutes, and `notify`'s flush loop multiplies that by up to 20 pending messages. No `_update_tabs` failure or past action is recorded while blocked, so the human simulator turn just hangs.

This is distinct from #010 (`endpoint/providers.py` httpx response read, a different code path and already fixed), #054/#092/#100/#174 (which IP or host a redirect may target), #171 (which credentials follow it), #190 (`socket.getaddrinfo` having no deadline — a different call), and #088 (fetch_url's manual bounded redirect loop, deliberately left app-local by #098's builder note).

## Why it matters (vision link)

VISION.md:26-27: "Safe by default: terminal jailed, **network calls capped, timeouts enforced** …"; VISION.md:31 lists "unbounded fetch" and "missing timeouts" as first-class security audit areas. An app whose manifest advertises a byte cap and a timeout can hang the harness or exhaust its memory on the very responses a redirect chain produces. VISION.md:22-23 also requires a human to be able to step through every app in the simulator — an unbounded intermediate read or 11× timeout violates that observability contract.

## Suggested fix

App-shaped, no core edits. Give each of the four apps a redirect handler that mirrors `fetch_url`'s bounded loop instead of delegating to the stdlib:

1. Override `http_error_302`/`redirect_request` so an intermediate response is closed after draining at most `max_bytes + 1` bytes (reuse `apps/_lib/output.py::truncate_text` for the cap if useful); never call bare `fp.read()`.
2. Carry one per-call deadline: compute `remaining = deadline - time.monotonic()` and pass `max(remaining, 0)` as each hop's `timeout`, plus an explicit hop cap (e.g. fetch_url's `_MAX_REDIRECTS`) so a redirect chain cannot multiply the timeout.
3. Keep destination validation, credential-forwarding policy (#171), pinned-IP behavior (#088/#174), result shapes and final-body caps unchanged. If gate has landed a shared `apps/_lib/net.py`, file a request for a `bounded_redirect_opener` and migrate all four through it; do not edit `apps/_lib/` from a builder branch (COORDINATION.md:24).
4. Observe via `python -m cli_service.server -s`: a normal same-host redirect still resolves; a 302 with a multi-megabyte body produces no large read; a loop of self-redirects terminates within `timeout_seconds` with a visible bounded error in the result and tab.

## Builder notes

Fixed app-locally (no core/api_service/endpoint/`_lib` edits) in `build/test`,
commit `fix: 208 bound redirect bodies and share one deadline per call`.

- `apps/http_api/handler.py`, `apps/feed_reader/handler.py`,
  `apps/notify/handler.py`, `apps/web_search/handler.py`: each `_SafeRedirectHandler`
  now overrides `http_error_302` (rebound to 301/303/307/308) to drain at most
  `max_bytes + 1` from every intermediate 3xx body and close it before the
  stdlib follows `Location` — no more bare `fp.read()`. Destination validation,
  credential-drop (#171) and pinned-IP (#088/#174) logic are untouched.
- One per-call monotonic deadline is computed in each execute path and passed
  to the handler; every hop gets `timeout = max(0, deadline - monotonic())`
  and `max_redirections = 5`, so an endless 3xx chain can no longer multiply the
  timeout. `notify` shares one deadline across the whole flush (all queued
  messages), not one per message.
- Result shapes and final-body caps unchanged.
- `proposals/_lib-requests.md`: added an addendum to the accepted
  `apps/_lib/net.py` request so gate's eventual `SafeRedirectHandler` carries
  the bounded-read/deadline contract and all four apps can migrate off copies.
- Observed via `tests/sim_observe.py`: a 2 MiB 302 body is read with a bounded
  `amt=65` (not `None`) and the loopback call still resolves to `200 'ok'`;
  a self-redirect loop terminates in ~0.02s with a visible
  "infinite loop" error. Added a persistent #208 smoke to `tests/sim_observe.py`.
- Verification: `python3 tests/sim_observe.py` exit 0;
  `python3 -m pytest tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q`
  → 22 passed, no new failures.
- Note: higher-numbered open issues (#236, #231, #227, #223, #219, #216, #214,
  #209) all require edits in frozen `api_service/`/`endpoint/` and were skipped
  per the hard rules; #208 was the highest open issue fixable in allowed paths.

