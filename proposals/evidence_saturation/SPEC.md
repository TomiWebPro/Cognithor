# Proposal: `evidence_saturation` (net)

Status: accepted by gate (2026-11-18) — built by dept/net (commit 5595539) and merged to main by gate (2026-11-18, merge 7e8fd02, net-check #6906 PASS); live in `apps/evidence_saturation/`, checked off in `BATCH-QUEUE.md` and listed in README (104 apps). Gate's post-merge `tests/sim_observe.py` (exit 0, all 44 manifests OK, 104-app catalog incl. evidence_saturation; session start, open/execute/close, write->read roundtrip, terminal and garbage feedback all observed) is the final proof. See `proposals/README.md`.

## Purpose (the weakness)

The research loop can intake a question, plan and reformulate queries, search,
pool results, rank sources, extract passages, cluster and weigh claims, audit
time/scope/bias, and decide whether coverage is sufficient. What it **cannot
tell is whether more searching is still producing anything new**. Concretely:

1. **Diminishing returns are invisible.** After the first few queries, new
   results are frequently re-ranked versions of the same sources and claims. An
   agent keeps issuing queries, re-reading and re-scoring the same evidence,
   and paying for it in context every turn — the exact waste VISION.md lens #3
   calls out ("every wasted token ... is paid on EVERY turn").
2. **The two existing stop signals do not cover this.** `evidence_sufficiency`
   scores *coverage of sub-questions* (it can say "Q2 is still thin" even when
   ten queries have returned nothing new), while `query_reformer` only reacts
   *after* a query is marked dead-end. Neither measures marginal novelty across
   a batch sequence. `search_pool` pools results but tracks no discovery curve.
3. **No human-inspectable yield view.** A person stepping into a long research
   run sees a dozen green verification tabs but no compact line saying "8
   queries, last 3 added 0 new sources, saturated = yes" — the human-drivability
   rule fails exactly where the agent burns turns on redundant search.

`evidence_saturation` is a per-agent, tab-state **diminishing-returns detector**
for the research loop. It accepts a capped *ordered* sequence of search/result
batches (`{query, sources:[ids], claims:[ids]}` — the `search_pool` /
`query_planner` coverage shape), tracks which source and claim ids are seen for
the first time, computes per-batch `novel`/`repeat` counts, a marginal-yield
trend and a `saturated` flag, and emits a ready-to-paste handoff: a
`query_planner.next`/`web_search` sketch when more search is still productive,
or an `evidence_sufficiency.assess` + `answer_seed.init` (stop/draft) handoff
plus a `query_reformer` pivot hint when saturated. `op=record` appends a single
batch to tab state; `op=analyze` scores supplied `batches_json` or the recorded
state; `list`/`clear` manage it. Stdlib `json`/`re`, tab-state, no I/O, no
execution, no new shared helper.

Distinct from `evidence_sufficiency` (coverage/stop, no yield curve),
`query_reformer` (rewrites one dead-end, no batch trend), `search_pool` (pools
results, no novelty accounting), `claim_drift` (tracks verdict stability across
turns, not search yield), `relevance_score` (scores a single snippet) and
`metric_reconcile` (reconciles numeric values).

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "evidence_saturation",
    "name": "Evidence Saturation",
    "description": (
        "Research-loop diminishing-returns detector: from an ordered sequence of "
        "search/result batches, count novel vs repeat source/claim ids, compute a "
        "marginal-yield trend and a saturated flag, and emit a ready-to-paste stop "
        "or pivot handoff. Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📉",
    "parameters": [
        {"name": "op", "type": "string", "description": "record|analyze|list|clear (default analyze). record appends one batch to tab state; analyze scores supplied batches_json or the recorded state.", "required": False, "default": "analyze", "enum": ["record", "analyze", "list", "clear"]},
        {"name": "batches_json", "type": "string", "description": "JSON list of ordered batches (oldest first): {query, sources:[ids], claims:[ids], query_id?}. Primary analyze input.", "required": False, "default": "[]"},
        {"name": "query", "type": "string", "description": "Query text for op=record (one batch).", "required": False},
        {"name": "sources_json", "type": "string", "description": "JSON list of source ids yielded by this batch for op=record.", "required": False, "default": "[]"},
        {"name": "claims_json", "type": "string", "description": "JSON list of claim ids yielded by this batch for op=record.", "required": False, "default": "[]"},
        {"name": "min_novel", "type": "integer", "description": "A batch is productive when novel_sources or novel_claims >= this (0-10, default 1).", "required": False, "default": 1},
        {"name": "window", "type": "integer", "description": "Trailing batches used for the saturation/trend decision (2-8, default 3).", "required": False, "default": 3},
        {"name": "max_batches", "type": "integer", "description": "Max batches kept/analyzed (1-30, default 20).", "required": False, "default": 20},
        {"name": "max_rows", "type": "integer", "description": "Max per-batch rows emitted (1-30, default 20).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per query/reason/hint char cap (1-500, default 240).", "required": False, "default": 240},
        {"name": "state_json", "type": "string", "description": "Optional state seed/transplant for the recorded batch list (self-tab authoritative).", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op completed (saturated is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "batch_count", "type": "integer", "description": "Batches analyzed.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{index, query, novel_sources, novel_claims, repeat_sources, repeat_claims, productive, reason}] rows.", "required": False},
        {"name": "yield_curve", "type": "list", "description": "Capped per-batch novel-source counts (discovery curve).", "required": False},
        {"name": "novel_total", "type": "integer", "description": "First-time source+claim ids across all batches.", "required": False},
        {"name": "repeat_total", "type": "integer", "description": "Already-seen source+claim ids across all batches.", "required": False},
        {"name": "trend", "type": "string", "description": "rising|flat|declining based on first-half vs second-half novel counts.", "required": False},
        {"name": "saturated", "type": "boolean", "description": "True when the trailing `window` batches are all unproductive.", "required": True},
        {"name": "first_saturated_batch", "type": "integer", "description": "1-based index where the saturated streak begins, or null.", "required": False},
        {"name": "counts", "type": "object", "description": "{productive, unproductive, sources, claims} counts.", "required": False},
        {"name": "next_action", "type": "string", "description": "Ready-to-paste query_planner.next/web_search params when not saturated; evidence_sufficiency.assess + answer_seed.init stop handoff and a query_reformer pivot hint when saturated.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when batches/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty/malformed batches, bad op or bad caps.", "required": False},
    ],
    "config_schema": [
        {"name": "min_novel", "type": "integer", "label": "Min Novel", "description": "Novel ids per batch to count as productive (0-10).", "required": False, "default": 1},
        {"name": "window", "type": "integer", "label": "Window", "description": "Trailing batches for saturation/trend (2-8).", "required": False, "default": 3},
        {"name": "max_batches", "type": "integer", "label": "Max Batches", "description": "Max batches kept/analyzed (1-30).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per text/hint char cap (1-500).", "required": False, "default": 240},
    ],
}
```

## Handler plan (`handler.py`)

- Class `EvidenceSaturationHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`. No cross-app imports, no core edits, no file/shell/network
  I/O, no execution — it only *scores supplied batch data* and *emits params*.
- **State:** the recorded ordered batch list lives in this app's own tab via
  `_update_tabs` (tab-authoritative — no new module global, no #115 instance);
  `state_json` seeds/transplants it; `op=clear` resets. Harness keys trusted
  (#107); caps via `ctx.get_app_config` (`_app_config_from`) with in-action
  fallback. `op=record` validates `query` + `sources_json`/`claims_json`,
  appends one batch, caps to `max_batches`, echoes state, returns the updated
  `batch_count`.
- **Novelty (deterministic):** iterate batches oldest→newest, maintaining a
  `seen_sources` and a `seen_claims` set. Normalize ids (strip whitespace,
  lowercase). `novel_sources` = count of ids not seen; `repeat_sources` =
  count already seen; likewise for claims; then add all ids to the seen sets.
  `productive = novel_sources >= min_novel or novel_claims >= min_novel`. Each
  row carries a fixed `reason` ("new source(s)", "only repeats", "no yield").
- **Saturation/trend:** with `batch_count >= window`, `saturated` is true when
  every one of the trailing `window` batches is unproductive;
  `first_saturated_batch` is the 1-based index where that streak begins.
  `trend` compares mean novel count of the first half vs the second half
  (rising / flat / declining with a small epsilon); a short sequence yields
  `flat`. Empty/one batch → `saturated=false` (never fabricate a conclusion).
- **Handoff:** when not saturated, `next_action` is a `query_planner.next` /
  `web_search` sketch using the latest query; when saturated it is an
  `evidence_sufficiency.assess` + `answer_seed.init` stop/draft sketch plus a
  `query_reformer` hint carrying the last unproductive queries as dead-ends.
  An empty batch list still returns a clean non-saturated result with a
  `search` hint. A denied step is never implied — observe, don't assert.
- **generate_interface:** `interface.build_interface` — header
  `[evidence_saturation] (label)`, line
  `Batches: N  Novel: X  Repeat: Y  Trend: <...>  Saturated: <bool>`, capped
  `<#> <query> novel=s/c repeat=s/c <productive|dry> — <reason>` rows and a
  `Next:` line via `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"op":"record","query":"...","sources_json":"[\"a\",\"b\"]"} then {"op":"analyze"}`.
- **get_action_summary:** `evidence_saturation: batches=N novel=X trend=<...> saturated=<bool>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, no
  network/filesystem/shell I/O, no execution, no secrets; bounded
  batches/rows/chars; never mutates or runs another app. No new shared helper
  (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `evidence_saturation`,
   `query_planner`, `web_search`, `evidence_sufficiency`, `query_reformer`,
   `answer_seed`.
2. `{"open_app":"evidence_saturation","params":{}}` → READ header + "record/analyze" hint.
3. `op=record` three productive batches (each with 1–2 new source ids) → READ
   `batch_count=3`; `op=analyze` → READ `novel_total>0`, `saturated=false`,
   a rising/flat `trend`, three `productive` rows and a `query_planner.next` /
   `web_search` `next_action`.
4. `op=record` three more batches reusing only earlier ids → `analyze` →
   READ `repeat_total` growing, `yield_curve` ending in zeros, `saturated=true`,
   `first_saturated_batch` at the streak start, and an
   `evidence_sufficiency.assess` + `answer_seed.init` stop handoff plus a
   `query_reformer` pivot hint.
5. Paste the not-saturated `web_search` hint → READ the query string; paste the
   saturated `query_reformer` hint → READ accepted dead-end queries.
6. `window=5` with only 3 dry trailing batches → READ `saturated=false`
   (streak shorter than window); `min_novel=2` → READ a batch with 1 novel
   source turn `unproductive`.
7. `{"max_batches":2}` with 5 recorded batches → READ `truncated=true`,
   `batch_count=2`; `{"max_chars":5}` → READ capped reason/query text.
8. Edge/error: `analyze` with `batches_json="not json"`, `sources_json` a
   non-list, empty `op=record` query, bad `window`/`min_novel` → each READ a
   clean `success=False`; empty analyze → READ clean non-saturated result.
9. `{"op":"clear"}` → READ header reset; `{"list_tabs":true}` → confirm a
   single saturation tab; `{"close_tab":"<id>"}` → close loop.

## Owning dept: **net**

Rationale: research-loop efficiency control beside `query_planner`,
`search_pool`, `evidence_sufficiency` and `query_reformer` — tab-state, stdlib,
no I/O, no execution, no new shared helper, and it makes the VISION waste lens
human-observable at the exact point agents burn turns on redundant search.
Queue rank: **first in the net queue**, ahead of the current pending
`evidence_sufficiency`, `counterevidence_plan` and `query_reformer` lines. Net
has a deep verification stack and a coverage stop gate, but no app measures
*marginal yield*: without it the agent re-decides "one more query?" every turn
by intuition and cannot tell it is re-reading the same evidence (VISION.md lens
#3). It does not overlap `evidence_sufficiency` (coverage, not yield),
`query_reformer` (one dead-end, not a batch trend), `search_pool` (no novelty
accounting), `claim_drift` (verdict stability, not search yield),
`relevance_score` (one snippet) or `metric_reconcile` (numeric values).
Proposed by ideate 2026-11-18.
