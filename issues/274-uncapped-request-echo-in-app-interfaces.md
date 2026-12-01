# [P1] Uncapped model-supplied request fields are re-rendered verbatim in app tabs on every turn

- Status: done
- Area: waste
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `apps/web_search/handler.py:272-275` — `query = (query or "").strip()`; no length cap anywhere in `execute`.
  - `apps/web_search/handler.py:339`, `:372-375`, `:379`, `:404` — the raw string is stored as `result["query"]` and emitted as `f"  Query: {query}"`; `generate_web_search_interface` has no line cap or width cap at all.
  - `apps/file_search/handler.py:97`, `:216-219` — raw `query` echoed as `Query:` / `Root:`; no cap on either path.
  - `apps/memory_search/handler.py:74-75` vs `:133-136` — `search_memory` truncates its *local* `query` to 500 chars, but the renderer prefers the untouched `params["query"]`, so that cap never reaches the tab before execute.
  - `apps/list_directory/handler.py:135-136`, `apps/terminal/handler.py:249` — `Requested path:` / `$ <command>` echo raw model input verbatim.
  - `core/agent/runner.py:833-849`, `sim_agent_service/simulator.py:233-258` — model-supplied `open_app` params pass through; reserved-key stripping bounds keys, not values.
  - `core/app/app_manager.py:953-1017` — `generate_interface()` runs for every tab on every context rebuild.
  - Contrast: #004/#051/#053/#090 cover unbounded *result* blobs; #072 fixed request fields being *dropped* after execute; none bounds the request echo itself.

## Problem

A model can open a tab with:

```json
{"command":"open","app_id":"web_search","params":{"query":"AAAA....(50,000 chars)"}}
```

`strip_reserved_action_keys` keeps `query`, so ~50 KB is persisted in `agent_open_apps.params`. Both the pre-execute and post-execute `generate_web_search_interface()` render that exact string as a single `Query:` line (`apps/web_search/handler.py:374` and `:379`) — nothing truncates it, and even the result-row bounds that do exist (snippet `[:240]` at `:395`) apply only to search hits, not to the request echo. `file_search` (`Query:`/`Root:` at `:216-219`), `memory_search` (`:133-136`), `list_directory` (`:135-136`) and `terminal` (`:249`) have the same shape.

Because state is tabs and never a transcript (agent.md rule 1), a one-time request string becomes a permanent per-turn cost: one 50 KB line is re-sent to the model on every rebuild. The global budget (#041) only engages above 32,000 chars and responds by collapsing the whole body, so the cost is still paid once and the request becomes unobservable exactly when it is largest.

## Why it matters (vision link)

VISION.md:24-25 — "every wasted token in `generate_interface()` is paid on EVERY turn. Bloat is the enemy." VISION.md:22 — a human must be able to step into the agent's shoes; a request line that is silently dropped by compaction is not observable. Bounding request echoes is an app-local concern (the tab renders them), so it fits extension-only growth.

## Suggested fix

One session, app-local (no core edit): add a small request-line cap (e.g. existing `apps/_lib/output.py::truncate_text` to ~200 chars plus a `...` marker) to the request echoes in `web_search`, `file_search`, `memory_search`, `list_directory` and `terminal`. In `memory_search`, prefer the already-capped `result["query"]` over raw `params["query"]`. Keep the full value in `params` if downstream execute needs it; only bound what is rendered. Append a `_lib` request for a shared `request_line()` helper if the copies would otherwise drift. Verify by observation in `python -m cli_service.server -s`: open a tab with an oversized query and confirm the interface shows one bounded line, both before and after execute.

## Builder notes
Batch-G (2fd2b86, merged 7fe86bc): fix + flipped/passing baseline or new regression test; targeted 74 passed + sim_observe green.

