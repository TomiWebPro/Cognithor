# Proposal: `relevance_score` (net)

Status: accepted by gate (2026-11-17) — built by dept/net and merged to main by gate (2026-11-17); live in `apps/relevance_score/`. See `proposals/README.md`.

## Purpose (the weakness)
The research loop has strong apps for *finding* and *judging authority* of
sources but none for judging **topical relevance to the question**. The
pipeline is `query_planner` (decompose goal) → `web_search` / `search_pool`
(pool + dedupe results) → `source_rank` (authority / freshness / metadata) →
`fetch_url` (spend the fetch budget). The gap is between `source_rank` and
`fetch_url`:

1. **Agents fetch authoritative but irrelevant sources.** `source_rank` scores
   HTTPS, domain suffix, trusted domains and freshness — a `.gov` page about
   an unrelated topic ranks above a small blog that directly answers the
   sub-question. With context rebuilt each turn, a small model re-eyeballs
   snippets inconsistently and burns the fetch budget on documents it must
   then re-read and discard (VISION.md lens #3 — every wasted token is paid on
   EVERY turn).
2. **No inspectable relevance signal.** `search_pool` reports per-query *yield*
   (how many results) and `query_planner` reports *coverage* (which sub-queries
   were issued), but neither says how well a result matches the goal. A human
   stepping into the simulator sees a ranked-by-authority list with no
   "this one actually answers the question" marker.
3. **No ready-to-paste next step.** After ranking, the agent must still conjure
   a `fetch_url` call for the right URL from scratch each turn.

`relevance_score` is a read-only, deterministic **topical-relevance scorer**:
given a goal/sub-query and a capped list of candidate results
(`{id, title, url?, snippet?, query?}`), score each by normalized token
overlap with the goal (stopword-filtered, with query-term, exact-phrase and
numeric-cue bonuses), emit capped ranked rows `{id, score, matched_terms,
reason, url}`, a `top_id`, a `low_count`, and a ready-to-paste `fetch_url`
params sketch for the top result. Tab-state, stdlib-only, fully
human-observable in the simulator. Distinct from `source_rank` (authority /
freshness, not relevance), `search_pool` (dedup / yield) and `claim_extract`
(mines claims from already-fetched text). No I/O, no new shared helper.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "relevance_score",
    "name": "Relevance Score",
    "description": (
        "Read-only topical-relevance scorer for research loops: score capped "
        "search/result candidates against a goal by stopword-filtered token "
        "overlap plus phrase/number/query bonuses, emit ranked rows, a top_id "
        "and a ready-to-paste fetch_url params sketch. Offline, stdlib, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🎯",
    "parameters": [
        {"name": "op", "type": "string", "description": "score|clear (default score).", "required": False, "default": "score", "enum": ["score", "clear"]},
        {"name": "goal", "type": "string", "description": "Research goal / sub-query candidates are scored against.", "required": False, "default": ""},
        {"name": "results_json", "type": "string", "description": "JSON array of candidates {id, title, snippet?, url?, query?}. Primary input.", "required": False},
        {"name": "query", "type": "string", "description": "Optional sub-query whose terms get an extra relevance bonus.", "required": False, "default": ""},
        {"name": "stopwords_extra", "type": "list", "description": "Extra stopwords to ignore when tokenizing.", "required": False, "default": []},
        {"name": "min_score", "type": "number", "description": "Candidates below this score are low-relevance (0-1, default 0.15).", "required": False, "default": 0.15},
        {"name": "max_results", "type": "integer", "description": "Max candidates consumed (1-100).", "required": False, "default": 40},
        {"name": "max_rows", "type": "integer", "description": "Max ranked rows emitted (1-100).", "required": False, "default": 40},
        {"name": "max_chars", "type": "integer", "description": "Per reason/title char cap (max 1000).", "required": False, "default": 300},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a scoring pass completed (a low-relevance result is valid).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "goal", "type": "string", "description": "Goal used for scoring.", "required": False},
        {"name": "scored_count", "type": "integer", "description": "Number of candidates scored.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{id, score, matched_terms, reason, url}] rows, score desc.", "required": False},
        {"name": "top_id", "type": "string", "description": "Id of the highest-scoring candidate.", "required": False},
        {"name": "top_score", "type": "number", "description": "Score of the top candidate.", "required": False},
        {"name": "low_count", "type": "integer", "description": "Candidates scoring below min_score.", "required": False},
        {"name": "fetch_params", "type": "string", "description": "Ready-to-paste fetch_url params sketch for the top candidate.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when results/rows/text were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty/malformed results_json, missing id or missing goal.", "required": False},
    ],
    "config_schema": [
        {"name": "min_score", "type": "number", "label": "Min Score", "description": "Low-relevance threshold (0-1).", "required": False, "default": 0.15},
        {"name": "max_results", "type": "integer", "label": "Max Results", "description": "Maximum candidates consumed (1-100).", "required": False, "default": 40},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per reason/title char cap (max 1000).", "required": False, "default": 300},
    ],
}
```

## Handler plan (`handler.py`)
- Class `RelevanceScoreHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits, no file/shell/network I/O, no writes.
- **State:** last scoring summary echoed into this app's own tab via
  `_update_tabs` under the same `_tab_label` so it survives the per-turn
  context rebuild (the `source_rank`/`answer_draft` tab-authoritative pattern
  — no new #115 global). An explicit `results_state` param wins so a human can
  seed/transplant state. Harness keys trusted/injected (#107); caps via
  `ctx.get_app_config` with an in-action fallback.
- **Input:** `op=score` parses `results_json` (a JSON list of candidates); a
  non-list / oversized / missing-`id` item is a clean `success=False` error.
  Cap `max_results`. `goal` must be non-empty (else clean error). `op=clear`
  resets the tab.
- **Scoring (deterministic, per candidate, each with an inspectable reason):**
  - Tokenize `goal` (+ `query` terms) and each candidate's `title` + `snippet`
    with `\b[a-z0-9]+\b`, lowercased, dropping a built-in stopword set plus
    `stopwords_extra`; cap token counts.
  - `base = |goal_terms ∩ candidate_terms| / |goal_terms|` (goal-term coverage,
    0-1). Bonuses: `+0.1` if an exact goal phrase of >=2 words appears in the
    title, `+0.1` if a goal number appears in title/snippet, `+0.1` if a
    `query` term appears (query is the active sub-question). Clamp to 1.0.
  - `matched_terms` = sorted intersection; `reason` cites coverage + bonuses
    applied (e.g. "2/4 goal terms; +phrase; +number").
  - Sort candidates by `score` desc (stable tiebreak on id); `top_id` /
    `top_score` from the first; `low_count = #{score < min_score}`. A low
    relevance result is `success=True` (a valid result, not an error).
  - `fetch_params` = ready-to-paste `{"url": "<top_url>", "max_bytes": 65536}`
    sketch for the top candidate (omit when the top candidate has no url).
- **generate_interface:** `interface.build_interface` — header
  `[relevance_score] (label)`, `Goal: <goal>  Scored: N  Top: <id> (<score>)  Low: L`,
  capped `<id> <score> [matched_terms] — <reason>` rows and a `Fetch:
  <fetch_params>` hint via `output.truncate_lines` (~50 lines).
  Empty hint: `execute with {"goal": "rust async runtime benchmarks", "results_json": "[{\"id\":\"r1\",\"title\":\"Tokio vs async-std benchmark\",\"url\":\"https://example.com/bench\",\"snippet\":\"...\"}]"}`.
- **get_action_summary:** `relevance_score: scored=N top=<id> score=<s> low=L`.
- **Safety:** deterministic, read-only, stdlib only; no I/O, no writes, no
  execution, no secrets; bounded candidates/rows/chars. Never mutates a tab
  other than its own. No new shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `relevance_score`.
2. `{"open_app": "relevance_score", "params": {}}` → READ header + "Not executed
   yet" hint.
3. `score` with `goal="python sandbox security"` and three candidates — one
   title/snippet "Restricted Python sandbox with import blocklist" (strong),
   one authoritative-but-off-topic "Ancient Roman coinage" (weak), one partial
   "Python import" → READ ranked rows with scores, `matched_terms`, reasons and
   `top_id` = the strong match.
4. `{"query": "import blocklist"}` → READ a `+query` bonus in the strong
   match's reason and its score rising.
5. `{"min_score": 0.5}` → READ `low_count` growing (weak candidates flag low).
6. Candidate with a goal number in the snippet → READ `+number` in reason;
   exact 2-word phrase in title → READ `+phrase`.
7. `{"results_json": "not json"}`, a JSON object instead of a list, and an item
   missing `id` → READ clean `success=False` errors; empty `goal` → clean error.
8. `{"max_results": 1}` / `{"max_rows": 1}` on a 3-candidate input → READ
   `truncated=True` and a single row.
9. `{"op": "clear"}` → READ header reset; `fetch_params` READ as a
   ready-to-paste `fetch_url` `{"url": ..., "max_bytes": ...}` sketch for the
   top candidate.
10. `{"list_tabs": true}` → confirm `_update_tabs` kept a single scorer tab;
    `{"close_tab": "<id>"}` → close loop.

## Owning dept: **net**
Rationale: it is the missing relevance filter of the research loop, beside
`source_rank` (authority) and `fetch_url` (fetch) — offline, stdlib, tab-state,
no new shared helper, and it stops the loop spending fetch budget on
authoritative-but-irrelevant sources. Queue rank: **first in the net queue** —
net is fully built/idle, and this closes the last pre-fetch ranking gap so
`web_search`→`search_pool`→`source_rank`→`relevance_score`→`fetch_url` picks
sources that actually answer the sub-question. Distinct from `source_rank`,
which never scores topical match.
