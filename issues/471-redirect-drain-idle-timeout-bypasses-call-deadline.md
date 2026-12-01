# [P1] Per-call deadline is not enforced while draining intermediate 3xx bodies — a trickling redirect hangs the turn indefinitely

- Status: done
- Area: security
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `apps/http_api/handler.py:311-328` — `http_error_302` calls `fp.read(self.max_bytes + 1)` at `:318` with no wall-clock bound; `self.deadline` (set at `:446`) is only copied into `req.timeout` at `:327` for the *next* hop, never checked during the drain
  - `apps/feed_reader/handler.py:302-317` — identical shape (`fp.read` at `:308`, deadline applied only at `:317`; origin `:502`)
  - `apps/notify/handler.py:237-252` — identical (`fp.read` at `:243`, deadline applied only at `:252`; shared flush deadline computed at `:368`)
  - `apps/web_search/handler.py:197-212` — identical (`fp.read` at `:203`, deadline applied only at `:212`; origin `:330`)

## Problem

Done #208 fixed the *size* of the 3xx body and the "fresh full timeout each hop" problem by overriding `http_error_302` to drain at most `max_bytes + 1` bytes and carry one per-call monotonic deadline. But the deadline is consulted only *after* the drain, when it is stamped onto the next hop's `req.timeout`:

```python
# apps/http_api/handler.py:317-327 (byte-identical in the other three apps)
try:
    fp.read(self.max_bytes + 1)          # <-- socket idle timeout only
except Exception:
    pass
finally:
    fp.close()
if self.deadline is not None:
    req.timeout = max(0.0, self.deadline - time.monotonic())   # next hop only
```

`urllib`'s socket timeout is an **idle** timeout: it resets on every byte received. `HTTPResponse.read(amt)` blocks until it has `amt` bytes or EOF, so a server that dribbles one byte every `< timeout_seconds` seconds keeps `fp.read(max_bytes + 1)` alive forever — the idle clock restarts on each byte, the cap is never reached, and the connection is never closed. The shared `deadline` computed in each execute path is never checked inside that read, so neither the advertised timeout nor the redirect-hop cap is enforced during the drain.

Reachability: with `http_api`, a prompt-injected model supplies a *public* `base_url` (public destinations are permitted), which replies `302` and then trickles its body without ever ending — `execute_http_api` hangs with no error, no partial result, and no `_update_tabs` failure. The same primitive reaches `feed_reader` (model-supplied `url`), `web_search` (hijacked upstream), and `notify` (compromised configured webhook, multiplied across the queued messages in `_flush`). The read runs on the agent/simulator main thread inside `execute`, so one such call stalls the entire turn and the human cannot step into the agent's shoes.

This is a residual hole left by the #208 fix, not a duplicate: #208 is marked **done** and its builder notes claim the deadline is now shared across every hop, but the drain itself was left outside that deadline. Open #227 describes the same idle-timeout blind spot in `endpoint/providers.py` (the LLM gateway, a different code path); #218 is `fetch_url`'s manual redirect loop; #283 is the `notify` flush loop's message-count multiplication. None names the 3xx-body drain in these four urllib apps.

## Why it matters (vision link)

VISION.md:26-27 — "network calls capped, timeouts enforced"; VISION.md:31 lists "missing timeouts" as a first-class security lens. VISION.md:22-23 requires a human to always be able to step into the agent's shoes through the simulator: a rehearsal command that hangs forever with no error or observable progress breaks that contract. The fix is app-local, so it fits VISION.md:12-15 extension-only growth.

## Suggested fix

App-shaped, no core edits (`apps/_lib/` remains gate-owned — file a `_lib` request via `proposals/_lib-requests.md` if the four copies should converge):

1. In each of the four `http_error_302` overrides, bound the drain by the *remaining wall-clock budget*, not just the byte cap. Compute `remaining = max(0.0, self.deadline - time.monotonic())` before the read and either (a) set a short socket timeout on `fp` for the drain and loop on remaining time and bytes, or (b) read in small chunks with an explicit `time.monotonic() > self.deadline` check after each chunk, breaking out when exhausted. Keep closing `fp` in `finally`.
2. On timeout, raise/surface an observable bounded error (or return a failure result and emit `_update_tabs`) instead of silently following the redirect, so the simulator turn ends with a visible outcome rather than hanging.
3. Apply the same remaining-budget check to `req.timeout` as today (already present) so the two mechanisms compose. Keep destination validation, credential-drop (#171), pinned-IP (#088/#174), result shapes and final-body caps unchanged.
4. Observe via `python -m cli_service.server -s`: a normal same-host redirect still resolves; a loopback server that sends a `302` then trickles its body one byte every few seconds terminates within `timeout_seconds` with a visible error, instead of blocking forever. Add one smoke per affected app (or a single shared smoke) exercising the trickling-drain case.

## Builder notes
Batch-C (2519dec, merged dd478df): network fix + regression test in tests/test_batch_c_network_regressions.py or flipped baseline. Targeted 75 + app-smoke green.
