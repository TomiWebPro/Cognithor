# [P1] `web_search` follows HTTP redirects without destination validation (SSRF/unbounded network fetch)

- Status: open
- Area: security
- Found: 2026-11-17 by cognithor-audit (run #current)
- App/core paths:
  - `apps/web_search/handler.py:103-131` (`execute_web_search` posts to hardcoded DDG Lite endpoint via `urllib.request.urlopen` with default redirect handling)

## Problem
`web_search` performs an outbound HTTP request but relies on `urllib.request.urlopen`'s default opener, which automatically follows redirects with no destination policy checks:

```python
# apps/web_search/handler.py:111-131
req = urllib.request.Request(
    _SEARCH_URL,  # https://lite.duckduckgo.com/lite/
    data=data,
    headers={...},
    method="POST",
)
...
with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
    status = getattr(resp, "status", None) or resp.getcode()
    raw = resp.read(_MAX_BODY_BYTES + 1)
    ...
```

Although the initial URL is hardcoded, a redirect response (or a DNS/edge path that returns 3xx to another host) can cause urllib to follow to an arbitrary destination, including loopback/private/link-local/internal endpoints. Unlike `fetch_url` (which was hardened with destination validation and a safe redirect handler in prior issues), `web_search` has no scheme/host/IP allow-or-block checks on redirect targets. Timeout and read-size caps limit resource use, but not where the request is sent.

## Why it matters (vision link)
`VISION.md` audit lens: "Safe by default: ... network calls capped, timeouts enforced..." and security requires bounded/controlled network fetch behavior. An app that can be induced to reach internal network targets undermines harness safety guarantees, even when the nominal endpoint is public.

## Suggested fix
App-shaped hardening in `apps/web_search/handler.py` (no core changes), reusing the safety posture already established for `fetch_url`:
1. Build an opener with a redirect handler that validates every redirect target before following (restrict to expected public host(s)/scheme for DDG Lite, or at minimum block loopback/private/link-local/multicast/reserved/unspecified IP literals and resolved addresses). Reject redirects to disallowed destinations with a structured error result.
2. After the request, defensively re-check the final URL/host (and consider whether POST-to-GET redirect semantics are acceptable; if needed, disable cross-host redirects entirely and treat unexpected redirects as errors since the endpoint is known).
3. Keep existing timeout (`_MAX_TIMEOUT`) and body-size (`_MAX_BODY_BYTES`) bounds intact.
4. (Inventive) Factor or reuse a small shared "safe HTTP GET/POST" helper in `apps/_lib/` if it avoids duplicating redirect/SSRF policy logic between `fetch_url` and `web_search`, but keep behavior explicit and app-local if a shared helper would be premature.
5. Verify via `python main.py -s` or `tests/sim_observe.py` patterns that a normal web search still works and that redirected-to-disallowed destinations are blocked with an observable error.
