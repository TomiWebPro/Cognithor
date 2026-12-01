# [P1] HttpProvider has no total wall-clock deadline; a trickling provider hangs every agent turn

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `endpoint/providers.py:16` (`MAX_TIMEOUT_SECONDS = 120`), `:194-199` (`_resolved_timeout_seconds`), `:207-211` (`_build_client`)
  - `endpoint/providers.py:159` (`with client.stream(...)`), `:301-315` (`for raw_line in resp.iter_lines()` — the elapsed-time blind spot)
  - `endpoint/manager.py` (`EndpointManager.chat`) — the single universal path every agent LLM call takes

## Problem

The gateway clamps a *per-operation* timeout, not a request deadline:

```python
# endpoint/providers.py:194-211
def _resolved_timeout_seconds(self) -> int:
    ts = int(self.record.timeout_seconds or 60)
    return max(1, min(ts, MAX_TIMEOUT_SECONDS))   # 120

def _build_client(self):
    ts = self._resolved_timeout_seconds()
    timeout = httpx.Timeout(connect=min(10.0, float(ts)), read=float(ts),
                            write=float(ts), pool=float(ts))
    return httpx.Client(base_url=self.record.base_url, timeout=timeout)
```

httpx `read=120s` is an **idle** timeout: it resets on every byte/chunk received.
`chat()` opens a stream at `:159` and loops `for raw_line in resp.iter_lines():`
at `:301`. A provider (or a hijacked endpoint via open #183) that emits one SSE
line every, say, 100 seconds forever never trips the 120 s cap — each read restarts
the clock — yet the request never finishes. There is no `time.monotonic()` deadline
anywhere in the path.

Size caps do not help: #010/#216 bound *bytes*, not time. #190 is DNS-resolution
time only, and #218 is `fetch_url`'s manual redirect loop, not the gateway. A single
slow/hostile provider therefore blocks its `chat()` call indefinitely, and because
this is the one universal LLM path, it stalls the agent and the human simulator with
no error and no observable progress.

## Why it matters (vision link)

`VISION.md:26-27` — "network calls capped, **timeouts enforced**"; `VISION.md:31`
lists "missing timeouts" as a first-class security audit area. A per-operation idle
timeout is not an enforced timeout when the operation never idles. `VISION.md:22-23`
requires a human to step through every turn — a hung gateway leaves no turn to
observe.

## Suggested fix

`endpoint/` is frozen by `VISION.md:13-15`, so a narrow security exception is
**unavoidable here**: apps never construct the HTTP client and cannot impose a
request deadline, so there is no app-shaped fix for a gateway stall. State this in
the commit.

1. In `chat()`, compute `deadline = time.monotonic() + _resolved_timeout_seconds()`
   once at the start of the request.
2. Check remaining time inside `_parse_streaming` (`:301` loop) and
   `_read_bounded_bytes` (`:251`), raising the existing bounded `RuntimeError` shape
   (with `provider`/`url`/`bytes_read`) when exhausted — so a trickle fails exactly
   like an oversized response does today.
3. Wrap `with client.stream(...)` in an overall deadline (`anyio.fail_after`, or pass
   the *remaining* budget into each read) so even a provider that dribbles bytes
   without newline is bounded.
4. Keep templates, usage harvesting, byte caps, and the clamped `httpx.Timeout`
   unchanged. Verify by pointing a provider at a local stub that emits one line
   every few seconds with a small `timeout_seconds`: the call must fail at the
   deadline rather than run forever, and the error must be visible in the simulator.

## Builder notes
Batch-C (2519dec, merged dd478df): network fix + regression test in tests/test_batch_c_network_regressions.py or flipped baseline. Targeted 75 + app-smoke green.
