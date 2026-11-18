# Proposal: `query_reformer` (net)

Status: accepted by gate (2026-11-18) — built by dept/net (commit eef14f8) and merged to main by gate (2026-11-18); live in `apps/query_reformer/`, checked off in `BATCH-QUEUE.md` and listed in README (111 apps).
See `proposals/README.md`.

## Purpose (the weakness)

The research loop now plans searches (`query_planner`), pools and dedupes
results (`search_pool`), scores authority and relevance (`source_rank`,
`relevance_score`, `source_diversity`) and decides when evidence is ready
(`evidence_matrix`) — but it has **no recovery when a query is a dead end**.
`query_planner` can mark a query `answered` / `deadend`, yet nothing rewrites it.
Concretely:

1. **A dead-end angle is dropped, not recovered.** Marking a query `deadend`
   removes it from `query_planner.next`, so the sub-question behind it stays
   unanswered. The agent either re-runs the identical failing query (wasting the
   fetch budget) or silently loses that angle of coverage — and `answer_review`
   only checks coverage of the *draft*, so the loss is never flagged.
2. **Reformulation is improvised every turn.** With context rebuilt each turn,
   synonyms, narrowing/broadening, `site:` hints and as-of/year tweaks are
   re-derived by hand, inconsistently (VISION.md lens #3 — every wasted token is
   paid on EVERY turn). Small local models often just repeat the same query.
3. **No inspectable "why it failed / what to try" view.** A human stepping into
   the simulator sees a bare `deadend` marker with no reason and no candidate
   rewrite, weakening the human-drivability rule exactly where research stalls.

`query_reformer` is a deterministic, offline, tab-state **dead-end query
reformulation adapter** for the research loop — the search-side analogue of
`failure_recovery`: given capped dead-end queries (`{query, reason?, yield?,
query_id?}` — the shape `query_planner.coverage` + `search_pool` per-query yield
+ `relevance_score` produce), an optional `goal`, `terms`, `as_of` and a small
override `synonyms` map, apply a fixed, documented set of rewrite strategies
(`add_term`, `drop_term`, `quote_phrase`, `site_hint`, `add_year`, `synonym`),
de-duplicate rewrites against already-tried queries, and emit capped
reformulation rows, per-strategy counts, an `unrecoverable` list and
ready-to-paste `query_planner.add` / `web_search` params. Stdlib `json`/`re`,
no network/filesystem/execution, fully human-observable. Distinct from
`query_planner` (a query ledger with `next`, no rewriting), `search_pool`
(pools/dedupes *results*), `relevance_score` (scores result snippets),
`question_intake` (specifies the question up front) and `failure_recovery`
(compose-step retry policy).

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "query_reformer",
    "name": "Query Reformer",
    "description": (
        "Offline dead-end query reformulation adapter for the research loop: "
        "from capped dead-end queries plus an optional goal/terms/as_of and a "
        "small synonyms map, apply fixed rewrite strategies (add_term, "
        "drop_term, quote_phrase, site_hint, add_year, synonym), dedupe against "
        "already-tried queries, and emit ranked reformulations, strategy counts, "
        "an unrecoverable list and ready-to-paste query_planner / web_search "
        "params. Stdlib, tab-state, no network, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔁",
    "parameters": [
        {"name": "op", "type": "string", "description": "reformulate|clear (default reformulate).", "required": False, "default": "reformulate", "enum": ["reformulate", "clear"]},
        {"name": "deadends", "type": "list", "description": "List (or JSON string) of {query, reason?, yield?, query_id?} dead-end queries.", "required": False},
        {"name": "goal", "type": "string", "description": "Optional research goal; its tokens feed add_term / site_hint rewrites.", "required": False},
        {"name": "terms", "type": "list", "description": "Optional extra term bank for add_term (e.g. uncovered sub-question keywords).", "required": False},
        {"name": "as_of", "type": "string", "description": "Optional year/date string for add_year (e.g. '2026').", "required": False},
        {"name": "synonyms", "type": "object", "description": "Optional {term: [synonym, ...]} overrides layered on the tiny built-in table.", "required": False},
        {"name": "exclude", "type": "list", "description": "Already-tried queries to suppress (dedupe), from query_planner's ledger.", "required": False},
        {"name": "strategies", "type": "list", "description": "Subset of the fixed strategy order to apply (default all, in documented priority).", "required": False},
        {"name": "max_queries", "type": "integer", "description": "Max dead-end queries processed (1-40).", "required": False, "default": 20},
        {"name": "max_rows", "type": "integer", "description": "Max reformulation rows emitted (1-80).", "required": False, "default": 40},
        {"name": "max_chars", "type": "integer", "description": "Per query/reason char cap (1-500).", "required": False, "default": 240},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when at least one dead-end query was processed and a report was emitted.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied."},
        {"name": "input_count", "type": "integer", "description": "Dead-end queries processed."},
        {"name": "rows", "type": "list", "description": "Capped [{source_query,query,strategy,reason}] rows, unique and de-duplicated.", "required": False},
        {"name": "unrecoverable", "type": "list", "description": "Capped {query,reason} rows with no safe rewrite (e.g. empty after normalization).", "required": False},
        {"name": "skipped", "type": "list", "description": "Capped queries suppressed because the rewrite was already tried (exclude/prior state).", "required": False},
        {"name": "counts", "type": "object", "description": "Number of rewrites per strategy applied.", "required": False},
        {"name": "next_query_params", "type": "string", "description": "Capped ready-to-paste web_search params for the highest-priority rewrite.", "required": False},
        {"name": "planner_params", "type": "string", "description": "Capped ready-to-paste query_planner.add params carrying the rewrites as pending queries.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when queries/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty/malformed deadends, bad op/caps/strategies/synonyms.", "required": False},
    ],
    "config_schema": [
        {"name": "max_queries", "type": "integer", "label": "Max Queries", "description": "Max dead-end queries processed (1-40).", "required": False, "default": 20},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Max reformulation rows emitted (1-80).", "required": False, "default": 40},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per query/reason cap (1-500).", "required": False, "default": 240},
    ],
}
```

## Handler plan (`handler.py`)

- Class `QueryReformerHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`. No cross-app imports, no core edits, no file/shell/network
  I/O, no execution — it only *emits params* for `web_search`; it never calls it.
- **State:** last report echoed into this app's own tab via `_update_tabs`
  (tab-authoritative); `op=clear` resets. Harness keys trusted; caps via
  `ctx.get_app_config` (i.e. `_app_config_from`) with in-action fallback. The
  de-dupe set is the union of `exclude` and queries emitted in prior state.
- **Input:** decode `deadends` from a JSON string or native list; each item must
  have a non-empty `query` string. Cap to `max_queries`, char-cap queries/reasons.
  Validate `strategies` against the fixed enumerated set; `synonyms` must map a
  string to a list of strings; `as_of` is char-capped. Empty/malformed deadends,
  bad op/caps/strategies/synonyms → clean `success=False`, state unchanged.
- **Rewrite strategies (fixed documented priority):** `site_hint` (append a
  `site:` token when `goal`/`terms` contains a domain-ish token), `add_term`
  (append one unused token from `goal`/`terms`), `drop_term` (remove a
  low-value/stop word token), `quote_phrase` (quote the two most informative
  adjacent tokens), `add_year` (append `as_of` when present and absent),
  `synonym` (replace one token via the built-in tiny table or `synonyms`
  override). Only strategies in `strategies` (default all) are applied, in that
  order; a rewrite identical to its source or already in the de-dupe set is
  skipped. A query that normalizes to empty, or yields zero unique rewrites, is
  listed in `unrecoverable` with a fixed reason.
- **Rows:** `{source_query, query, strategy, reason}` with `reason` a capped
  fixed phrase ("deleted low-value token 'x'", "added site: token from goal",
  ...). Per-strategy `counts`; rows ranked by strategy priority then source
  order, capped to `max_rows`.
- **Ready-to-paste next actions:** `next_query_params` = `web_search` params
  (`query` = top rewrite), `planner_params` = `query_planner.add` params carrying
  the rewrites as `pending` queries with a `source_query` note. Omitted with a
  hint when there are no rewrites.
- **generate_interface:** `interface.build_interface` — header
  `[query_reformer] (label)`, `Deadends: <n>  Rewrites: <r>  Unrecoverable: <u>  Skipped: <s>`,
  capped `<strategy> <query> — <reason>` rows and a capped `Next:` line via
  `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"op":"reformulate","deadends":[{query,reason?}],"goal":"..."}`.
- **get_action_summary:** `query_reformer: <op> -> deadends=<n> rewrites=<r> unrecoverable=<u>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, no
  network/file/shell I/O, no execution, no secrets; bounded queries/rows/chars;
  never mutates another tab. No new shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `query_reformer`,
   `query_planner`, `web_search`.
2. `{"open_app":"query_reformer","params":{}}` → READ header + "reformulate" hint.
3. Reformulate three dead ends with a `goal`, a `terms` list and `as_of=2026` →
   READ `rows` with distinct strategies, `counts`, `unrecoverable`, `skipped`,
   and `input_count=3`.
4. READ `next_query_params` and `planner_params`; paste `next_query_params` into
   `web_search` and `planner_params` into `query_planner` → READ accepted params.
5. Exclude path: put one emitted rewrite in `exclude` and re-run → READ it in
   `skipped` and absent from `rows`.
6. Override path: `synonyms={"latency":["response time"]}` → READ a `synonym`
   row using the override; `strategies=["drop_term"]` → READ only drop_term
   rewrites and updated `counts`.
7. Unrecoverable path: a dead end that is only stop words → READ it in
   `unrecoverable` with a fixed reason and no rewrite row.
8. Caps/edges: 12 dead ends with `max_queries=8`, `max_rows=10` → READ
   `truncated=true` and exactly 10 rows.
9. Error paths: empty `deadends`, malformed JSON, `{"op":"nope"}`,
   `strategies=["bogus"]`, `synonyms={"x":"notalist"}` → each READ a clean
   `success=False`; `{"op":"clear"}` → READ empty.
10. `{"list_tabs":true}` → confirm a single query-reformer tab;
    `{"close_tab":"<id>"}` → close it.

## Owning dept: **net**

Rationale: it is front-of-research-loop query work beside `query_planner`,
`search_pool` and `relevance_score`, offline and stdlib-only with tab state and
no network calls of its own. Queue rank: **first in the net queue** — net is
fully built/idle (no unchecked items), and while the loop can mark a query
`deadend` it cannot rewrite it, so failed angles are dropped or re-run verbatim
and the reformulation is improvised every turn. This is the missing
search-recovery half of the research loop, the counterpart of `failure_recovery`
in the compose loop. It does not overlap `query_planner` (ledger/`next`, no
rewriting), `search_pool` (pools/dedupes results), `relevance_score` (scores
snippets), `question_intake` (question specification) or `failure_recovery`
(compose-step retry). Proposed by ideate 2026-11-18.
