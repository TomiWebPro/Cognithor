# [P1] `HttpProvider` creates a new `httpx.Client` per chat call (avoidable per-turn overhead)

- Status: done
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
Fix dept run (build/fix), synced via `git merge origin/main` first —
 Already up to date, no conflicts.

Selection: all three open P0s are app-local in dept-owned dirs (#088 net
 `apps/fetch_url`, #095 fs `apps/sqlite_query`, #099 dev `apps/python_sandbox`)
 — off-limits to fix per COORDINATION.md hard rule 4 / dept ownership. The
 oldest open P1s are also out of scope: #015 (gate-owned `apps/_lib/` + fs
 apps), #023/#030/#031 (fs apps). #039 is the oldest open issue with a
 concrete, still-present defect in fix-owned code (`endpoint/providers.py`),
 so it was worked here.

Implemented (endpoint-only, no core/app dirs touched):
- `endpoint/providers.py`: `HttpProvider` now lazily creates ONE reusable
  `httpx.Client` and keeps it on the instance, keyed to its immutable
  connection settings (`base_url` + clamped `timeout_seconds`). `chat()` uses
  `_get_client()` instead of building/tearing down a client per call, so
  keep-alive and connection pooling now work across turns and fallback
  attempts. Settings changes transparently rebuild (and close) the old
  client. Added `close()` (idempotent) plus `_connection_key()` /
  `_resolved_timeout_seconds()` helpers. Request-level auth/headers/body are
  unchanged and still applied per call, so they are intentionally not part
  of the client key.
- `endpoint/manager.py`: added `_drop_provider_instance()` which closes the
  cached provider's client before eviction, and wired it into the existing
  eviction points (`test_model`, `register_provider`, `delete_provider`);
  added `EndpointManager.close()` to release all pooled clients explicitly.
- Behavior preserved: bounded reads, timeout capping, streaming/non-streaming
  parsing, error logging and auth/header handling are untouched. There is no
  app-shaped fix — the defect is entirely in the fix-owned HTTP provider.

Verified (observe, don't assert):
- Focused client-reuse observation (`/tmp/opencode/obs_039.py`, real local HTTP
  server): client id 132133078765920 on chat#1 and chat#2 (SAME client reused
  = True); after changing `base_url`, chat#3 got a NEW client (id differs) and
  the key updated to the new base_url; `close()` left `_client=None`, and a
  second `close()` stayed clean. Content/tokens were correct on every call.
- `python3 tests/sim_observe.py`: exit 0, full output read — all manifests OK,
  whole interactive session completes with no regression, ends
  `OBSERVE SESSION COMPLETE`.

Commit: `fix: #039 reuse a single httpx.Client per HttpProvider instance`.
