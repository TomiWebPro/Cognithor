# [P2] Malformed URL port raises ValueError outside network apps' error path — labeled tab keeps stale success state

- Status: done
- Area: security
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - `apps/fetch_url/handler.py:215` — `port = parsed.port or (443 if parsed.scheme == "https" else 80)` at the tail of `_validate_destination()`, outside its `try` (`:187-190`); called at `:327`, **before** the handler's main `try` at `:350`
  - `apps/http_api/handler.py:201` — same unguarded `parsed.port` read outside its `try` (`:176-179`); called at `:425`, before the handler's `try` at `:449`
  - `apps/feed_reader/handler.py:195` — same unguarded read outside its `try` (`:170-173`); called at `:485`, before the handler's `try` at `:505`
  - `apps/web_search/handler.py:167` — `port = parsed.port or 443` in `_check_redirect_target()`, called on the redirect URL at `:221` (no ValueError guard)
  - `apps/notify/handler.py:191` — `parts.port or (...)` in `_pinned_ip_for()` for a webhook URL with no ValueError guard
  - `core/agent/runner.py:868-902` — handler exceptions are converted to a generic `handler exception: ValueError: ...` result and `process_tab_operations()` at `:903` is skipped; `sim_agent_service/simulator.py:647-669` mirrors this

## Problem

`urllib.parse.ParseResult.port` raises `ValueError` for a malformed port —
`http://example.com:abc/` → `ValueError: Port could not be cast to integer value
as 'abc'`; `http://example.com:99999/` → `ValueError: Port out of range
0-65535` (verified on this box). In the three apps above the port is read
*after* the URL/scheme/host checks have passed but *outside* any `try`, and the
validator is invoked before the app's main network `try`. A model-supplied URL
therefore escapes the app's own structured error contract entirely.

Observed consequence: instead of `{"success": false, "error": "Invalid URL...
port", ...}` with the app's `_update_tabs` payload (e.g.
`apps/fetch_url/handler.py:47-62`), the dispatch path returns the generic
`handler exception: ValueError: ...`. Because the handler never returned a
result, `process_tab_operations()` is skipped, so an already-open labeled tab
keeps its previous success state while the agent sees only an opaque exception.
The same unguarded `.port` read sits in `web_search`'s redirect validator and
`notify`'s webhook resolver.

This is not `#047` (unhandled handler exceptions as a class — already fixed at
the dispatch layer; mine is a specific model-reachable input that bypasses the
app's own error/tab-update contract), nor `#061`/`#557` (failures that *do*
return `success:false` but fail to persist to a labeled tab). Grep of all 558
issues for `parsed.port`, `invalid port`, `malformed port`, `:99999` and `port
out of range` returns nothing; `#184` is about a trust-zone scheme/port bypass,
a different mechanism.

## Why it matters (vision link)

`VISION.md:26-27` — "Safe by default ... no secrets in code": malformed input
must produce a bounded, structured refusal, not an uncaught exception.
`VISION.md:22-23` — a human stepping into the agent's shoes via the simulator
must see the same truthful world; a stale labeled tab paired with an opaque
exception hides the real failure. The fix is app-local and honors extension-only
growth (`VISION.md:12-15`); no frozen-core edit.

## Suggested fix

One session covering the three network apps; `web_search`/`notify` can be
checked in the same pass.

1. In each `_validate_destination()`, read the port defensively:
   `try: port = parsed.port except ValueError: return "Invalid URL port"`, then
   fall back to `443`/`80` when the port is absent. Return the malformed-port
   message through the app's normal `success:false` result shape so the app's
   `_update_tabs` payload is attached and the labeled tab records the failure.
2. Do **not** change the dispatch-layer exception handler (`#047`), the SSRF /
   allowlist / pinning logic, caps, error strings for already-valid URLs, or
   `config_schema`.
3. Verify by observation, not assertion (agent.md testing rules): in
   `python -m cli_service.server -s`, execute `fetch_url`/`http_api`/
   `feed_reader` against `http://example.com:abc/` with a labeled tab already
   open, and READ the rebuilt context — confirm a structured invalid-port
   error, that the tab now shows the failed state, and that the agent's turn
   continues.

## Builder notes
Batch-M1 (a4ce2c7, merged 5924e64): fix + regression/baseline test; targeted suites + sim_observe green.

