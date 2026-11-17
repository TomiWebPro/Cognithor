# [P1] `HttpProvider` creates a new `httpx.Client` per chat call (avoidable per-turn overhead)

- Status: open
- Area: waste
- Found: 2026-11-16 by cognithor-audit
- App/core paths:
  - `endpoint/providers.py:87-136,168-176` (`chat`, `_build_client`)

## Problem
Each LLM request builds and tears down a fresh HTTP client:

```python
def chat(...):
    ...
    client = self._build_client()
    ...
    with client.stream("POST", url, json=body, headers=headers) as resp:
        ...

def _build_client(self):
    import httpx
    ...
    timeout = httpx.Timeout(connect=min(10.0, float(ts)), read=float(ts), write=float(ts), pool=float(ts))
    return httpx.Client(base_url=self.record.base_url, timeout=timeout)
```

This prevents connection reuse/keep-alive pooling across calls to the same provider and repeats client/setup work on every agent turn (and on every fallback attempt), even though the provider record/config is stable for the `HttpProvider` instance lifetime.

## Why it matters (vision link)
VISION.md: "Lean and fast: context is rebuilt every turn..." and unnecessary overhead is paid repeatedly. Provider calls are on the critical path of every interaction; avoiding redundant connection setup reduces latency and resource churn without changing tool/tab semantics.

## Suggested fix
Inventive optimization (one session, endpoint-only):
1. Maintain a reusable `httpx.Client` on `HttpProvider` (lazily created) keyed to immutable connection settings (`base_url`, timeout config), and use it for `stream(...)` calls instead of constructing a new client each time.
2. Add safe lifecycle handling: recreate the client if relevant provider settings change, and ensure the client is closed when the provider/manager is torn down (or provide an explicit `close()` used by existing shutdown paths if present).
3. Preserve existing behavior: bounded reads, timeout capping, streaming/non-streaming parsing, error logging targets, and auth/header handling must remain identical.

## Builder notes
(leave empty; builder fills in what it did + commit)
