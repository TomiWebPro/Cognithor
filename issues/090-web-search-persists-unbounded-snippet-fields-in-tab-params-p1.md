# [P1] web_search persists unbounded result snippets in tab params (per-turn state bloat)

- Status: done
- Area: waste
- Found: 2026-11-17 by cognithor-audit (run #current)
- App/core paths:
  - `apps/web_search/handler.py:90-170` (`execute_web_search` stores full `title`/`url`/`snippet` strings per result; no per-field length cap before returning)
  - `apps/web_search/handler.py:214-225` (`generate_web_search_interface` truncates snippet only for display: 240 chars)
  - `apps/web_search/handler.py:249-259` (`WebSearchHandler.execute` persists full successful result snapshot into tab params via `_update_tabs`)

## Problem
`web_search` bounds result count (`max_results` clamped to 1..10) and response read size, but it does not bound the size of individual result fields it stores. Parsed snippets/titles/URLs are collected as full strings and returned in `result["results"]`; the handler then persists the entire successful result object into tab state:

```python
if tab_label and result.get("success"):
    stored = {k: v for k, v in result.items() if not k.startswith("_")}
    result["_update_tabs"] = [
        {"app_id": "web_search", "tab_label": tab_label, "params": {"result": stored}}
    ]
```

The interface renderer trims snippets for on-screen display (`snippet[:240] + "..."`), but that truncation does not affect the persisted snapshot. Large or adversarially verbose snippets from search HTML can therefore inflate stored tab params and any context that later serializes/renders from that state, even though the human-visible interface is compact.

## Why it matters (vision link)
`VISION.md` states: "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." Persisting unnecessarily large result payloads in tab params adds avoidable storage/serialization overhead and risks leaking verbose external content into rebuilt context or downstream summaries, contrary to the "Lean and fast" and "Safe by default" (bounded external data) goals.

## Suggested fix
App-local, one-session fix in `apps/web_search/handler.py` (no core changes):
1. Cap stored/result field lengths at parse/normalization time (e.g. max chars for `title`, `url`, `snippet`) and/or store a compact snapshot separate from any transient full data; ensure truncation is reflected consistently in `result` and in what gets persisted via `_update_tabs`.
2. Keep `result_count`, `truncated`, `source`, and essential per-result observability (title, URL, short snippet) intact so simulator users can still understand what was found.
3. Optionally (inventive) add a small total byte/char budget for the persisted `results` array to guarantee bounded tab state regardless of upstream markup.
4. Verify via `python main.py -s` / web_search execute that a normal query still renders readable results and that stored tab params remain compact.

## Builder notes
App-local fix in `apps/web_search/handler.py` only — no core/`_lib`/README/BATCH-QUEUE/queue edits; net app dir was not being actively built (net builder pending, not running). Added parse-time field budgets (`_MAX_TITLE_CHARS=200`, `_MAX_URL_CHARS=500`, `_MAX_SNIPPET_CHARS=240` — the snippet cap matches the existing interface render cap) plus `_cap_text` / `_compact_result_fields`. `execute_web_search` now caps `title`/`url`/`snippet` once, so both the returned `result` and the `_update_tabs.params.result` snapshot persisted into tab state are bounded (the snapshot is derived from `result`). Trimmed entries carry `fields_truncated: [...]` and the result carries top-level `fields_truncated: True`; the interface shows a short "(result fields truncated for bounded tab state)" line. `result_count`, `truncated`, and `source` semantics are unchanged, so ≤10 results × capped fields gives a hard bound on stored payloads regardless of upstream markup.

Verified: `python3 tests/sim_observe.py` exits 0 (`OBSERVE SESSION COMPLETE`, key `###` lines read); `python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed, no new failures (baseline was 3 passed). Direct observation through `WebSearchHandler.execute` with a 900-char title / 1200-char URL / 2000-char snippet: stored payload 1235 chars, fields capped at 200/500/240, `fields_truncated` flagged.

Commit: `fix: 090-web-search-persists-unbounded-snippet-fields-in-tab-params-p1` — hash `b34c56f7a6dbcb70caac9ec5b0be41a2928f84de` (code fix); status flip recorded in the follow-up closeout commit.
