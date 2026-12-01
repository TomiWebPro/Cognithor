# [P1] Every timed-out DNS lookup leaks a live daemon thread in five network apps

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `apps/fetch_url/handler.py:123-150` — `_getaddrinfo_bounded`; offending `:143-148`; callers at `:161`, `:305`, `:334`, `:349`
  - `apps/http_api/handler.py:110-137` — offending `:130-135`
  - `apps/feed_reader/handler.py:91-118` — offending `:111-116`
  - `apps/web_search/handler.py:110-137` — offending `:130-135`
  - `apps/notify/handler.py:63-90` — offending `:83-88`; callers at `:105`, `:193` and once per queued message in `_flush` (`:326+`)
  - Contrast: open #234 is scoped to the two *media* apps' `_run_bounded` workers; done #190 added the deadline but explicitly left the abandoned thread to finish.

## Problem

The five network apps carry byte-identical bounded DNS resolvers:

```python
# apps/fetch_url/handler.py:142-150 (same in http_api:129-136, feed_reader:110-117,
# web_search:129-136, notify:82-89)
thread = threading.Thread(target=worker, daemon=True)
thread.start()
budget = _DNS_TIMEOUT_CAP if timeout_seconds is None else min(
    float(timeout_seconds), _DNS_TIMEOUT_CAP
)
thread.join(timeout=max(0.0, budget))
if thread.is_alive():
    return None                    # worker abandoned, still inside getaddrinfo()
```

`socket.getaddrinfo` cannot be cancelled. When `join` expires the caller returns
its normal bounded error (`Could not resolve host: …`), but the worker — and
its closure over the hostname — stays alive for the resolver's entire retry
budget, which a blackholing or attacker-influenced resolver can stretch
indefinitely. There is no cap on how many such workers may be outstanding.

Amplification makes this more than a one-off leak: `fetch_url` resolves the same
hostname up to four times in one `execute` (initial validation at `:305`, per
redirect hop at `:334`, then pinned-IP resolution at `:349`) across up to five
hops; `notify` resolves once per queued message in `_flush` as well as in
`_validate_url`. A single model turn can therefore strand dozens of threads,
and repeated turns grow the process without bound. The rebuilt tab shows only
a normal capped error, so a human cannot observe the retained work.

## Why it matters (vision link)

`VISION.md:26-27` requires "network calls capped, timeouts enforced" and
`VISION.md:31` names missing timeouts / unsafe fetch as a first-class audit
area. A deadline that returns to the caller while leaving the underlying work
running is only half a timeout: resource exhaustion in the shared gateway
degrades every agent, not just the one issuing the call. It is also invisible
through the simulator (`VISION.md:22-23,35`), which reports success/failure but
never the accumulated workers. #234 established that abandoned timeout workers
are a reportable defect; these five call sites are the same defect with a much
larger reach and were not part of that issue.

## Suggested fix

App-shaped; builders must not edit gate-owned `apps/_lib/` (COORDINATION.md:24):

1. File/amend a `proposals/_lib-requests.md` request for a shared bounded
   resolver with an outstanding-worker cap; meanwhile apply one identical
   app-local guard in all five handlers: a module-level counter/semaphore
   (e.g. ≤2 DNS workers per app, ≤8 process-wide) checked *before* starting a
   thread. When saturated, return the existing `"Could not resolve host: …"`
   result immediately instead of spawning another worker.
2. Set a `done` flag in `worker`'s `finally`, close only over the hostname, and
   keep the current 5 s cap, all-addresses-public policy, allowlist and
   pinned-IP behaviour byte-for-byte unchanged.
3. Observe in `python -m cli_service.server -s` with `socket.getaddrinfo`
   deliberately stalled: issue many `fetch_url` and `notify` calls and read the
   thread count plus the tab results. The count must plateau at the cap while
   each call still returns the same visible bounded error. Run
   `tests/sim_observe.py` and read the full output.

## Builder notes
Batch-C (2519dec, merged dd478df): network fix + regression test in tests/test_batch_c_network_regressions.py or flipped baseline. Targeted 75 + app-smoke green.

