# [P1] fetch_url redirect loop multiplies the per-call timeout across hops (no overall deadline)

- Status: done
- Area: security
- Found: 2026-11-24 by cognithor-test-audit (run #audit-2026-11-24-issue-finder)
- App/core paths:
  - `apps/fetch_url/handler.py:14` (`_MAX_TIMEOUT = 30`), `:21` (`_MAX_REDIRECTS = 5`), `:270` (timeout clamp)
  - `apps/fetch_url/handler.py:292-345` — manual redirect loop; `:343-345` passes the *same full* `timeout_seconds` to `_single_pinned_request` on every hop
  - `apps/fetch_url/handler.py:226-232` — a brand-new `HTTPConnection` / `_PinnedHTTPSConnection` is built per hop with that fresh socket timeout
  - Contrast named in `issues/208-network-redirect-unbounded-body-and-timeout.md:12,40` — #208 deliberately scopes the four **urllib** apps and leaves fetch_url's manual loop out of its fix

## Problem

fetch_url has its own bounded redirect loop (hop cap `_MAX_REDIRECTS = 5`), which is why #208 used it as the "good contrast" to the stdlib redirect handler. But the loop carries no per-call deadline:

```python
# apps/fetch_url/handler.py:270,298,343-345
timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _MAX_TIMEOUT)  # <= 30s
...
while True:
    ...
    status, reason, resp, resp_headers = _single_pinned_request(
        parsed, pinned[0], method, req_headers, timeout_seconds)   # fresh full 30s EVERY hop
```

`_single_pinned_request` constructs a new connection with `timeout=timeout_seconds` on each iteration (`handler.py:226-232`). Therefore:

- A chain of 5 self-generated redirects can occupy ~5 × 30 s = **150 s** for one `execute` call, although the app advertises a 30 s timeout. Unlike #208's four apps, fetch_url does cap the hop count — but it caps hops, not total time.
- The socket timeout is a per-`recv` timeout, not a total deadline: a server that emits one byte just inside each timeout window can hold a single hop open indefinitely, so even the per-hop cap never fires.
- Each hop also re-runs `socket.getaddrinfo` (`:318,332`; the no-deadline DNS gap is tracked separately in #190), and no failure tab/`_update_tabs` is emitted until the loop returns, so the human simulator turn simply hangs.

This is distinct from #208 (different code path, explicitly excluded there), #190 (DNS call itself), #088/#174 (which IP a hop may pin) and #054 (which destinations are allowed).

## Why it matters (vision link)

VISION.md:26-27 — "network calls capped, timeouts enforced"; VISION.md:31 lists "missing timeouts" as an audit area; VISION.md:22-23 requires a human to be able to step through every app in the simulator. A redirect chain turns a 30 s budget into minutes of unobservable blocking, or an unbounded hang under a trickling server.

## Suggested fix

App-shaped, no core edits (`apps/_lib/` remains gate-owned — file a `_lib` request only if several apps converge on the same helper):

1. In `execute_fetch_url`, compute one deadline at entry (`deadline = time.monotonic() + timeout_seconds`) and pass `remaining = max(0, deadline - time.monotonic())` into each `_single_pinned_request` call; when exhausted, return the existing bounded failure result shape with a "timeout" error instead of opening another hop.
2. Keep `_MAX_REDIRECTS`, destination re-validation/re-pinning per hop, the body byte cap, result shape and `past_action_summary` unchanged.
3. Observe via `python -m cli_service.server -s`: a normal same-host redirect still resolves; a loop of self-redirects terminates within the advertised `timeout_seconds` with a visible bounded error in the result and tab.

## Builder notes

Fixed on `build/test` in one commit (`fix: #218 bound fetch_url redirect chain with one overall deadline`).
`execute_fetch_url` now records `deadline = monotonic() + timeout_seconds` once at
entry and threads only the *remaining* budget into per-hop destination validation,
DNS resolution and `_single_pinned_request`; the loop and a second pre-connect
check return a bounded `success=false` result with `error: "Fetch timed out after
Ns"` when the budget is exhausted. Hop cap, per-hop destination re-validation /
re-pinning, body byte cap, result shape and `past_action_summary` are unchanged.
App-local only — no core / `_lib` / frozen-dir edits.

Observation (`/tmp/opencode/obs218/run.py`, offline stubbed hops, agent.md
"observe, don't assert"): a self-redirect loop with an advertised 1 s timeout
stopped after 4 hops with per-hop budgets `[1.0, 0.7, 0.399, 0.099]` and a visible
`Fetch timed out after 1s` failure in ~1.2 s (the old loop used a fresh 1 s per
hop, and up to ~150 s at the 30 s clamp); a normal single redirect still
resolved to `status=200`, `body='done'`.
`python3 tests/sim_observe.py` exited 0 and
`python3 -m pytest tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q`
reported 22 passed / no new failures, both before and after the change.

