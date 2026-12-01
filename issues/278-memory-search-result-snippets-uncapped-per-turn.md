# [P1] `memory_search` renders ~15 KB of model-sized snippets per turn behind a 50-*line*-only cap, and persists the full result

- Status: done
- Area: waste
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `apps/memory_search/handler.py:24-27` — `_MAX_MAX_RESULTS = 100`, `_MAX_SNIPPET = 600`, `_MAX_INTERFACE_LINES = 50`.
  - `apps/memory_search/handler.py:78-79` — both are model-settable: `max_results` clamped to 100, `snippet_chars` clamped to 600.
  - `apps/memory_search/handler.py:143-145` — each match renders two lines, with the snippet emitted verbatim: `lines.append(f"    {m.get('snippet', '')}")`.
  - `apps/memory_search/handler.py:153-157` — the only guard is a 50-*line* count cap; there is no per-line or total character cap.
  - `apps/memory_search/handler.py:180-187` — the full `matches` list is persisted into `agent_open_apps.params.result` with no size shaping.
  - `core/app/app_manager.py:56`, `:1081` — the global budget is 32,000 chars and collapses a tab section whole, so a ~15 KB `memory_search` tab is paid in full on ordinary turns.
  - `core/app/app_manager.py` #053 fix is a logging-only warning at 64 KB, not an enforced cap.

## Problem

The result-body renderer is capped by line count but every line's width is controlled by the model, so the cap does not bound cost:

```python
# apps/memory_search/handler.py:143-145, 153-157
for m in result.get("matches", []):
    lines.append(f"  [{m.get('tier', '?')}] {m.get('label', '')}")
    lines.append(f"    {m.get('snippet', '')}")
...
if len(lines) > _MAX_INTERFACE_LINES:          # 50 lines, no char budget
    lines = lines[:_MAX_INTERFACE_LINES - 1] + [...]
```

A model can open the tab with `{"max_results":100,"snippet_chars":600}`. Each match contributes a 600-char snippet line plus a label line, so the 50-line window admits ~25 matches × 600 chars ≈ **15,000 chars rendered on every rebuild** from this one tab — even though the app's own caps say 100 results. Separately, `:180-187` writes the *entire* matches list (up to ~60 KB) into tab params. Because state is tabs and never a transcript (agent.md rule 1), both costs are paid on every turn.

This is a different root cause from #274 (which bounds only the `Query:` echo line at `:133-136`), #090 (web_search snippet fields) and #053/#240 (generic tab-param helpers that warn rather than cap this result).

## Why it matters (vision link)

VISION.md:24-25 — "every wasted token in `generate_interface()` is paid on EVERY turn. Bloat is the enemy." VISION.md:22 — a human must be able to step into the agent's shoes. The fix is app-local, so it fits VISION.md:12-15 extension-only growth.

## Suggested fix

One session, app-local (no core edit):

1. Bound what is rendered: apply `apps/_lib/output.py::truncate_text` (or an equivalent cap) to each snippet line and add a total-character budget to `generate_memory_search_interface`, not just `_MAX_INTERFACE_LINES`.
2. Bound what is persisted: in `MemorySearchHandler.execute` (`:180-187`), store only the rendered subset of `matches` plus `match_count`/`returned_count`/`truncated`, not the full list.
3. Verify by observation in `python -m cli_service.server -s`: open the tab with `max_results=100, snippet_chars=600`, execute, and confirm the interface stays under a fixed character budget and the same interface is shown after reopen.

## Builder notes
Batch-G (2fd2b86, merged 7fe86bc): fix + flipped/passing baseline or new regression test; targeted 74 passed + sim_observe green.
