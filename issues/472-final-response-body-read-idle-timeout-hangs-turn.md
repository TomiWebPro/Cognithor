# [P1] Final 2xx body reads use idle socket timeouts — a trickling server hangs the whole turn despite the per-call deadline

- Status: done
- Area: security
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `apps/fetch_url/handler.py:401-406,432` — `remaining = deadline - time.monotonic()` is checked before connecting, then `body_bytes = resp.read(max_bytes + 1)` at `:432` reads the final body with no deadline check inside the read
  - `apps/http_api/handler.py:446,450,461` — `deadline = time.monotonic() + timeout_seconds` at `:446`, `opener.open(req, timeout=timeout_seconds)` at `:450`, `raw = resp.read(max_bytes + 1)` at `:461`; the deadline is only copied into `req.timeout` on redirect hops (`:327`)
  - `apps/feed_reader/handler.py:502,506,515` — same shape (`raw = resp.read(max_bytes + 1)` at `:515`)
  - `apps/web_search/handler.py:330,333,338` — same shape (`raw = resp.read(_MAX_BODY_BYTES + 1)` at `:338`)
  - `apps/notify/handler.py:389,395` — `opener.open(req, timeout=max(0.0, deadline - time.monotonic()))` at `:389`, then `raw = resp.read(max_body + 1)` at `:395`; the remaining budget is stamped once onto the socket, never re-checked
  - `core/agent/runner.py:821-933` and `core/app/app_manager.py:957-1012` — `execute` is synchronous; a blocked body read stalls the turn before any `_update_tabs`, result or past action is produced

## Problem

All five network apps now carry a per-call monotonic deadline (#208, #218, #471), but none of them consults it while reading the **final successful response body**. The byte cap bounds memory, not time:

```python
# apps/http_api/handler.py:446,450,461 (byte-identical shape in the others)
deadline = time.monotonic() + timeout_seconds          # :446 (stored on the redirect handler)
with opener.open(req, timeout=timeout_seconds) as resp: # :450
    ...
    raw = resp.read(max_bytes + 1)                      # :461 — socket idle timeout only
```

`urllib`'s socket timeout is a *per-`recv` idle* timeout: it resets on every byte received. `HTTPResponse.read(amt)` blocks until `amt` bytes or EOF, so a server that returns `200` and then dribbles one byte every `< timeout_seconds` seconds keeps the read alive indefinitely — the byte cap is never reached, the connection is never closed, and the deadline is never examined.

Observed on this box with a loopback stub that sends `200` + `Content-Length: 100000` then one byte every `0.15s`:

```
urllib.request.urlopen(url, timeout=1).read(65)
  -> returned after 3.0s with 20 bytes   (advertised timeout: 1s)
```

Keep trickling past 3 s and the call never returns. Reachability: in `fetch_url`, `http_api`, `feed_reader` and `web_search` the URL/host is model-supplied (a prompt-injected model may pick any public destination the policy allows); in `notify` the webhook is operator config that can be compromised. Every one of these handlers runs on the agent/simulator thread inside `execute`, so one such response hangs the entire turn with no error result, no `_update_tabs` failure state and no past action — a human cannot step into the agent's shoes because there is no observable outcome at all.

This is a residual sink, not a duplicate:

- Open #471 fixes the *intermediate 3xx body drain* (`fp.read()` inside four `http_error_302` overrides) and says nothing about the terminal 2xx body read; its fix text explicitly keeps final-body caps unchanged. It also does not cover `fetch_url`, which uses a manual redirect loop.
- Done #208 bounded 3xx bodies and per-hop timeouts in the four urllib apps; #218 gave `fetch_url` one overall deadline for its *redirect hops* — its builder note passes only `remaining` into `_single_pinned_request`, leaving the final `resp.read` guarded by that idle socket timeout. Neither inspects the final read.
- #227 is the LLM gateway (`endpoint/providers.py`), #283 is the `notify` flush loop's message-count multiplication, #265 is DNS resolver threads, #429 is a post-execute state replay. None names this read.

## Why it matters (vision link)

VISION.md:26-27 — "network calls capped, timeouts enforced"; VISION.md:31 lists "missing timeouts" as a first-class security lens. VISION.md:22-23 requires that a human can always step into the agent's shoes through the simulator: a rehearsal call that hangs forever with no visible progress or outcome breaks that contract. The fix is app-local, so it fits VISION.md:12-15 extension-only growth.

## Suggested fix

App-shaped, no core edits (`apps/_lib/` is gate-owned — do not edit it; if the five copies should converge, file a `_lib` request in `proposals/_lib-requests.md`):

1. In each `execute_*`, read the final body in small chunks (e.g. `resp.read(8192)`) with an explicit `time.monotonic() >= deadline` check after each chunk. Break out when the budget is exhausted and return the existing bounded failure shape (`success`/`ok` false, `error` naming the timeout, `past_action_summary`) plus an `_update_tabs` failure state so the human sees a terminal outcome. Keep `resp.close()` in `finally`.
2. Preserve the byte cap, final-URL/destination re-validation, pinned-IP connection, credential stripping, decode/preview logic and result shapes — the change is only *how* the read is timed.
3. For `fetch_url`, reuse the `deadline` already computed at `:401`; for the four urllib apps, reuse the `deadline` already stored at `:446`/`:502`/`:330`/the flush deadline at `:389`. Do not introduce a fresh full timeout.
4. Observe, don't assert (`agent.md` Testing rules): via `python -m cli_service.server -s`, a normal 200 still returns its body; a loopback stub that trickles a 200 body terminates within `timeout_seconds` with a visible bounded error in both the execute result and the tab. One shared smoke exercising the trickling-body case across the five apps is enough — no wording snapshots.

## Builder notes
Batch-C (2519dec, merged dd478df): network fix + regression test in tests/test_batch_c_network_regressions.py or flipped baseline. Targeted 75 + app-smoke green.

