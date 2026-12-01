# [P2] `notify` flush has no total wall-clock deadline — up to 600 s of network I/O in one turn

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `apps/notify/handler.py:325-393` — `_flush` loops over queued rows
  - `apps/notify/handler.py:337` — `for row in rows:` (up to `max_flush` messages)
  - `apps/notify/handler.py:347-350` — a fresh pinned opener (including per-message DNS via `_pinned_ip_for`, `:348`) is built for **each** message
  - `apps/notify/handler.py:355` — `opener.open(req, timeout=timeout)`: `timeout` is **per request**, not per flush
  - `apps/notify/handler.py:358` — a second `_validate_url` (another DNS resolution) per message on the response path
  - `apps/notify/handler.py:412-419` — `timeout` clamped to 1..30 s (`_MAX_TIMEOUT`, `:37`), `max_flush` clamped to 1..20 (`_MAX_MAX_FLUSH`, `:43`)
  - Contrast: open #227 (total deadline in `HttpProvider`), #218 (redirect-hop timeout multiplication in `fetch_url`), #265 (DNS worker-thread leak) — none covers `notify` flush

## Problem

`_flush` applies the configured timeout to each individual socket operation and repeats it for every queued message:

```python
# apps/notify/handler.py:333,337,354-355
rows = rows[:max_flush]                       # up to 20
for row in rows:
    ...
    with opener.open(req, timeout=timeout) as resp:   # timeout is PER request
```

With `max_flush=20` and `timeout=30` (both reachable through config, `:412-419`), plus a DNS resolution in `_pinned_ip_for` (`:348`) and another in `_validate_url` (`:358`) per message, one `execute` can block for roughly `20 × (30 s + DNS)` ≈ **600 s or more**. Each iteration also re-builds a pinned opener, so the per-message cost is not shared. There is no `time.monotonic()` deadline spanning the loop, no remaining-time check between messages, and no observable `timed_out` field in the flush result (`:383-393`). A single stalled webhook therefore freezes both the production agent turn and the human's `python -m cli_service.server -s` rehearsal for the full multiplication.

This is a different root cause from #265 (abandoned DNS worker threads), #262 (cleartext bearer token), #100/#171 (redirect SSRF) and #227 (missing total deadline in `HttpProvider` only). It is the same class as #218, which filed redirect-hop multiplication in `fetch_url`, but no issue covers the message-count multiplication in `notify`.

## Why it matters (vision link)

`VISION.md:31` names "missing timeouts" directly and `VISION.md:27` requires "timeouts enforced"; `VISION.md:26-27` — "network calls capped." `VISION.md:22-23` requires a human to step into the agent's shoes via the simulator: a rehearsal command that can hang for ten minutes is not an observable, bounded loop. The fix is app-local, so it fits `VISION.md:12-15` extension-only growth.

## Suggested fix

One session, app-local (no core edit):

1. In `_flush`, compute a single `deadline = time.monotonic() + timeout` at the top. Before each message — and before each DNS/connect step — check the remaining budget; when exhausted, stop processing remaining rows and include an observable `timed_out: true` plus the count of skipped rows in the returned dict (`:383-393`).
2. Pass `timeout=max(0.001, min(timeout, deadline - time.monotonic()))` to `opener.open` (`:355`) and thread the same remaining budget into `_pinned_ip_for`/`_build_pinned_opener` (`:347-350`) and the response `_validate_url` (`:358`). Keep per-request configs and result shape otherwise unchanged.
3. Verify by observation in `python -m cli_service.server -s`: configure a small timeout with several pending messages against a black-hole URL and confirm the flush returns promptly with `timed_out` and `skipped` visible in the tab/result, rather than blocking for `max_flush × timeout`.

## Builder notes
Batch-C (2519dec, merged dd478df): network fix + regression test in tests/test_batch_c_network_regressions.py or flipped baseline. Targeted 75 + app-smoke green.
