# Proposal: `search_pool` (net)

Status: accepted by gate (2026-11-17) — built by dept/net and merged to main by gate (2026-11-17); live in `apps/search_pool/`. See `proposals/README.md`.

## Purpose (the weakness)
The research loop fans out cleanly at the front and converges at the back, but
the middle hand-off is manual. `query_planner` expands a goal into several
queries; the agent runs `web_search` once per query, producing one result tab
each (`{title, url, snippet}` rows). To prioritize what to fetch, `source_rank`
needs a **single** `sources` list (`{url, title?, snippet?, date?}`). Nothing
bridges the two, so agents:

1. **Re-read and re-merge every search tab each turn.** Context is rebuilt
   every turn, so the same result lists are re-parsed and hand-copied into one
   list, paying for the same tokens repeatedly (VISION.md lens #3, waste).
2. **Dedupe inconsistently.** The same URL returned by two queries (with a
   `utm_*` tag, a trailing slash or a different fragment) is fetched twice,
   wasting `run_budget` fetches and producing duplicate notes in
   `source_notebook`. `source_rank` dedupes only within the list it is given —
   it cannot see across separate search tabs.
3. **Cannot see which queries paid off.** There is no per-query yield view, so
   the agent cannot tell a fruitless query (reformulate via `query_planner`)
   from a productive one, and the merge is lost to the next context rebuild.

`search_pool` is a per-agent, tab-state **result-set aggregator**: pool several
`web_search` result sets (explicit `sets` JSON, or optional allowlisted live-tab
reads of `web_search` tabs via the already-requested `tabs` helper with an
offline fallback), normalize `{url, title, snippet, date?}` rows, dedupe by
canonical URL (scheme/host lowercase, drop fragment + `utm_*`/tracking params +
trailing slash), track per-query yield and originating query, and emit a capped
unified `sources` list plus a ready-to-paste `source_rank_params` sketch. It is
deliberately distinct from `source_rank` (scores a supplied list) and
`query_planner` (plans queries) and `web_search` (one query's raw results).
Deterministic, offline, stdlib only, fully human-observable in the simulator.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "search_pool",
    "name": "Search Pool",
    "description": (
        "Per-agent tab-state aggregator for research loops: pool several "
        "web_search result sets, canonicalize/dedupe URLs across queries, track "
        "per-query yield, and emit a capped unified sources list with a "
        "ready-to-paste source_rank params sketch. Offline, stdlib, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🗂️",
    "parameters": [
        {"name": "op", "type": "string", "description": "pool|add|list|clear (default pool).", "required": False, "default": "pool", "enum": ["pool", "add", "list", "clear"]},
        {"name": "sets_json", "type": "string", "description": "JSON list of {query, results:[{title,url,snippet?,date?}]} sets (primary offline path).", "required": False, "default": "[]"},
        {"name": "tabs", "type": "list", "description": "Optional web_search tab labels to read instead of / in addition to sets_json (allowlisted fields).", "required": False},
        {"name": "prefer_first", "type": "boolean", "description": "On duplicate URL keep the first row's title/snippet/date (default true); else the longest snippet.", "required": False, "default": True},
        {"name": "max_sources", "type": "integer", "description": "Max unified source rows emitted (1-60).", "required": False, "default": 30},
        {"name": "max_sets", "type": "integer", "description": "Max result sets pooled (1-30).", "required": False, "default": 12},
        {"name": "max_url_chars", "type": "integer", "description": "Per URL/title/snippet char cap (max 1000).", "required": False, "default": 300},
        {"name": "max_chars", "type": "integer", "description": "Per query label char cap (max 500).", "required": False, "default": 120},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when at least one valid result set was pooled.", "required": True},
        {"name": "sources", "type": "list", "description": "Capped deduped [{url, title, snippet?, date?, query}] rows, ready for source_rank.", "required": False},
        {"name": "source_count", "type": "integer", "description": "Number of unified sources emitted.", "required": False},
        {"name": "raw_count", "type": "integer", "description": "Total result rows seen before dedupe.", "required": False},
        {"name": "duplicates", "type": "integer", "description": "Rows collapsed by canonical URL.", "required": False},
        {"name": "per_query", "type": "list", "description": "Capped [{query, raw, kept}] yield rows.", "required": False},
        {"name": "source_rank_params", "type": "object", "description": "Ready-to-paste source_rank params, e.g. {\"sources\": [...]}.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when sets/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty/invalid sets_json, bad URL or tab-read failure.", "required": False},
    ],
    "config_schema": [
        {"name": "max_sources", "type": "integer", "label": "Max Sources", "description": "Maximum unified source rows emitted (1-60).", "required": False, "default": 30},
        {"name": "max_sets", "type": "integer", "label": "Max Sets", "description": "Maximum result sets pooled (1-30).", "required": False, "default": 12},
        {"name": "max_url_chars", "type": "integer", "label": "Max URL Chars", "description": "Per URL/title/snippet char cap (max 1000).", "required": False, "default": 300},
    ],
}
```

## Handler plan (`handler.py`)
- Class `SearchPoolHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`;
  optional read-only `tabs` for allowlisted live-tab reads). No cross-app
  imports, no core edits, no I/O.
- **State:** canonical pooled `sources` + `per_query` keyed by `agent_id`,
  echoed into this app's own tab via `_update_tabs` under the same `_tab_label`
  (the `source_notebook`/`task_board` tab-authoritative pattern — no new #115
  global). An explicit `sources_state` param wins so a human can seed/transplant
  state. Harness keys trusted/injected (#107); caps via `ctx.get_app_config`
  with an in-action fallback.
- **Input:** parse `sets_json` (a JSON list; each set `{query, results:[...]}`);
  each result must have a non-empty `url` string. Optionally merge allowlisted
  `{url, title, snippet, date}` fields from `tabs` labels via the accepted
  `tabs` helper if present, with an offline fallback (skip missing tabs and
  report in `error`/interface note — never fail the whole pool on one bad tab).
  Cap sets at `max_sets`.
- **Canonicalize/dedupe:** `urllib.parse.urlsplit`; lowercase scheme/host, drop
  fragment, drop `utm_*` and common tracking params (`gclid`, `fbclid`, `ref`),
  strip trailing slash, keep path/query. Key on canonical URL; first row wins
  by default (`prefer_first`) else the row with the longest snippet; `date`
  (ISO `YYYY-MM-DD`) is preserved when present to feed `source_rank` freshness.
  Skip malformed URLs (no scheme/host) and cap char fields. Count `raw_count`,
  `duplicates`, and emit `per_query` yield (`raw`, `kept`) per set. Cap `sources`
  at `max_sources`.
- **Result:** `success=True` when at least one valid row was pooled (else
  clean `success=False` "no valid results"). `source_rank_params` is a
  ready-to-paste `{"sources": [...]}` sketch (same shape `source_rank` accepts).
  Ops: `pool` replaces state, `add` appends sets to existing state, `list` shows
  per-query yield, `clear` resets. Invalid JSON/no `url` → clean `success=False`
  errors. Echo into self-tab via `_update_tabs`.
- **generate_interface:** `interface.build_interface` — header
  `[search_pool] (label)`, `Sources: N  Raw: R  Duplicates: D  Sets: S`, capped
  `<n>. <url> <- <query>` rows and a `Rank:` line showing the ready-to-paste
  `source_rank` sketch via `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"sets_json": "[{\"query\": \"...\", \"results\": [{\"url\": \"...\", \"title\": \"...\"}]}]"}`.
- **get_action_summary:** `search_pool: sources=N raw=R duplicates=D sets=S`.
- **Safety:** deterministic, offline, stdlib only (`json`/`re`/`urllib.parse`);
  no network/filesystem/shell I/O, no writes, no secrets, no execution; bounded
  sets/rows/chars. No new shared helper (reuses `interface`/`output`; optional
  already-requested `tabs` helper with offline fallback).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `search_pool`.
2. `{"open_app": "search_pool", "params": {}}` → READ header + "Not executed
   yet" hint.
3. `execute` with `sets_json` = two sets: query "solar odds" returning
   `https://www.nasa.gov/a?utm_source=x` and a `https://edu.org/b` row, query
   "space weather" returning `https://www.nasa.gov/a/` (duplicate URL) and a
   `https://blog.example/c` row → READ `Raw: 4`, `Duplicates: 1`,
   `Sources: 3`, the deduped rows each tagged with its `query`, and `per_query`
   yields (`2/1`, `2/1`).
4. READ the `Rank:` line → a ready-to-paste `source_rank` params sketch with
   the unified `sources` array; paste into `source_rank` → ranked rows appear.
5. Include a `date: "2026-10-01"` row → READ it preserved in the source row and
   carried into `source_rank_params` (freshness input).
6. `{"prefer_first": false}` with a duplicate carrying a longer snippet → READ
   the longer snippet kept; a malformed URL row (`"not a url"`) → READ it
   skipped with `success=True` (or `success=False` if it was the only row).
7. `{"op": "add", "sets_json": "<third set>"}` → READ sources appended;
   `{"op": "list"}` → READ per-query yields; `{"op": "clear"}` → READ reset.
8. `{"sets_json": "not json"}` and `{"sets_json": "[{\"query\":\"x\",\"results\":[{}]}]"}`
   → READ clean `success=False` errors; `{"max_sources": 1}` → READ
   `truncated=True`.
9. `{"list_tabs": true}` → confirm `_update_tabs` kept a single pool tab;
   `{"close_tab": "<id>"}` → close loop.

## Owning dept: **net**
Rationale: it is the missing front-to-middle handshake of the research loop,
beside `query_planner` (which fans out queries) and `source_rank` (which ranks a
supplied list) — offline, stdlib, tab-state, no new shared helper. Queue rank:
**first in the net queue** — net is fully built/idle; this closes the last
manual merge in the research loop so agents stop re-reading and hand-copying
every `web_search` result tab each turn, and so duplicate URLs across queries
stop wasting fetches before `source_rank` even runs.
