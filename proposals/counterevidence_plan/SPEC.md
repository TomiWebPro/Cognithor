# Proposal: `counterevidence_plan` (net)

Status: accepted by gate (2026-11-18) — built by dept/net (commit 2a48a87) and merged to main by gate (2026-11-18); live in `apps/counterevidence_plan/`, checked off in `BATCH-QUEUE.md` and listed in README (111 apps).
See `proposals/README.md`.

## Purpose (the weakness)

The research loop is now very good at once it has evidence: it plans searches
(`query_planner`), pools/dedupes (`search_pool`), scores authority and relevance
(`source_rank`, `relevance_score`, `source_diversity`), compares sources
(`source_compare`), tracks conflicts and coverage (`evidence_matrix`), weighs
support vs. contradiction (`claim_verdict`), checks grounding/scope/freshness
(`grounding_check`, `generality_audit`, `temporal_audit`) and drafts/reviews the
answer (`answer_seed`, `answer_draft`, `answer_outline`, `answer_review`). But
**nothing tries to break the leading claim**. Concretely:

1. **Confirmation bias is invisible.** An agent that finds five supporting
   sources for a confident claim stops and ships it as settled. `claim_verdict`
   only weighs the contradictions *already present* in the supplied evidence;
   `evidence_matrix` only flags conflicts *already gathered*; `answer_review`
   checks coverage, citations and uncertain-as-fact — none asks "where is the
   evidence that would change this answer?". A single well-placed counter-source
   would flip the verdict, but nothing goes looking for it.
2. **Disconfirmation is improvised every turn.** With context rebuilt each turn,
   negation, "limitation/counterexample/retraction" angles and scope challenges
   are re-derived by hand and inconsistently (VISION.md lens #3 — every wasted
   token is paid on EVERY turn). Small local models simply don't do it.
3. **No inspectable bias signal.** A human stepping into the simulator sees a
   confident claim with citations and no indication that it has *zero*
   disconfirming evidence — weakening the human-drivability rule exactly where
   the answer is most at risk of being wrong.

`counterevidence_plan` is a deterministic, offline, tab-state **disconfirmation
planner** for the research loop — the epistemic counterpart of
`failure_recovery` (compose) and `query_reformer` (search recovery): from capped
leading claims (`{id/text, verdict?, confidence?, evidence:[{text, source,
stance}], scope?, as_of?}` — the `claim_verdict` / `claim_cluster` /
`evidence_matrix` shape), an optional `goal`, an already-tried query list and an
optional `as_of`, apply a fixed, documented set of disconfirmation strategies
(`negate_quantifier`, `reverse_relation`, `limitation_search`,
`counterexample_search`, `retraction_search`, `alternative_cause`,
`scope_challenge`), dedupe against tried/prior queries, and emit capped
challenge rows, per-strategy counts, an `unassailable` list, a `bias_flag` and
ready-to-paste `web_search` / `query_planner.add` params. Stdlib `json`/`re`, no
network/filesystem/execution — it only *emits params* for `web_search`, never
calls it. Distinct from `query_reformer` (rewrites dead ends), `query_planner`
(query ledger/`next`), `source_compare` (finds contradictions between two
sources), `evidence_matrix` (current evidence conflicts/coverage),
`claim_verdict` (weighs known contradictions) and `answer_review` (draft
coverage/citations).

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "counterevidence_plan",
    "name": "Counterevidence Plan",
    "description": (
        "Offline disconfirmation planner for the research loop: from capped "
        "leading claims plus an optional goal/tried/as_of, apply fixed "
        "disconfirmation strategies (negate_quantifier, reverse_relation, "
        "limitation_search, counterexample_search, retraction_search, "
        "alternative_cause, scope_challenge), dedupe against tried queries, and "
        "emit ranked challenge queries + a confirmation-bias flag and "
        "ready-to-paste web_search / query_planner params. Stdlib, tab-state, "
        "no network, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "⚖️",
    "parameters": [
        {"name": "op", "type": "string", "description": "plan|clear (default plan).", "required": False, "default": "plan", "enum": ["plan", "clear"]},
        {"name": "claims", "type": "list", "description": "List (or JSON string) of {id/text, verdict?, confidence?, evidence:[{text,source,stance}], scope?, as_of?} leading claims.", "required": False},
        {"name": "goal", "type": "string", "description": "Optional research goal; its tokens seed limitation/counterexample queries.", "required": False},
        {"name": "tried", "type": "list", "description": "Already-tried queries to suppress (e.g. query_planner ledger).", "required": False},
        {"name": "as_of", "type": "string", "description": "Optional year/date for scope_challenge (e.g. '2026').", "required": False},
        {"name": "strategies", "type": "list", "description": "Subset of the fixed strategy order to apply (default all).", "required": False},
        {"name": "min_confidence", "type": "integer", "description": "Confidence at/above which a claim with no contradicting evidence sets bias_flag (0-100).", "required": False, "default": 60},
        {"name": "max_claims", "type": "integer", "description": "Max claims processed (1-30).", "required": False, "default": 15},
        {"name": "max_rows", "type": "integer", "description": "Max challenge rows emitted (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "description": "Per query/reason char cap (1-300).", "required": False, "default": 200},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when at least one claim was processed and a report was emitted.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "input_count", "type": "integer", "description": "Claims processed.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{source_claim,query,strategy,reason}] rows, unique and de-duplicated.", "required": False},
        {"name": "counts", "type": "object", "description": "Number of challenge queries generated per strategy.", "required": False},
        {"name": "challenges", "type": "list", "description": "Capped claim ids/texts that produced at least one disconfirmation angle.", "required": False},
        {"name": "unassailable", "type": "list", "description": "Capped {claim,reason} rows with no safe disconfirmation angle found (e.g. no relation/quantifier).", "required": False},
        {"name": "bias_flag", "type": "boolean", "description": "True when a claim at/above min_confidence has zero contradicting/against evidence.", "required": True},
        {"name": "search_params", "type": "string", "description": "Capped ready-to-paste web_search params for the top challenge query.", "required": False},
        {"name": "planner_params", "type": "string", "description": "Capped ready-to-paste query_planner.add params carrying all challenge queries as pending.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when claims/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty/malformed claims, bad op/caps/strategies/min_confidence.", "required": False},
    ],
    "config_schema": [
        {"name": "max_claims", "type": "integer", "label": "Max Claims", "description": "Max leading claims processed (1-30).", "required": False, "default": 15},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Max challenge rows emitted (1-60).", "required": False, "default": 30},
        {"name": "min_confidence", "type": "integer", "label": "Min Confidence", "description": "Bias-flag confidence threshold (0-100).", "required": False, "default": 60},
    ],
}
```

## Handler plan (`handler.py`)

- Class `CounterevidencePlanHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`. No cross-app imports, no core edits, no file/shell/network
  I/O, no execution — it only *emits params* for `web_search`; it never calls it.
- **State:** last report echoed into this app's own tab via `_update_tabs`
  (tab-authoritative — no new module global); `op=clear` resets. Harness keys
  trusted; caps/threshold via `ctx.get_app_config` (i.e. `_app_config_from`)
  with in-action fallback. The de-dupe set is the union of `tried` and queries
  emitted in prior state.
- **Input:** decode `claims` from a JSON string or native list; each item needs
  a non-empty `text` (or `id`). Cap to `max_claims`; char-cap claim text, goal and
  reasons. Validate `strategies` against the fixed enumerated set, `min_confidence`
  in `0..100`, all `max_*` in range. Empty/malformed claims or bad values → clean
  `success=False`, state unchanged.
- **Bias detection:** a claim is a bias candidate when its numeric `confidence`
  >= `min_confidence` AND none of its `evidence` rows carry a
  `stance` in the fixed `{contradicts, against, refutes, negative}` set (string or
  numeric-normalized). `bias_flag = any(bias candidates)`. Never guesses a
  missing confidence/evidence — absence is simply not a candidate.
- **Strategies (fixed documented priority):** `negate_quantifier`
  (all/every/always/never → a scoped negation phrase), `reverse_relation`
  (increases/improves/causes → decreases/worsens/does not cause),
  `limitation_search` (append `limitations drawbacks failure cases`),
  `counterexample_search` (append `counterexample exception contrary study`),
  `retraction_search` (append `retracted corrected erratum withdrawn`),
  `alternative_cause` (append `alternative explanation confounder`),
  `scope_challenge` (append an opposite population/time qualifier from
  `scope`/`as_of`). Only strategies in `strategies` (default all) apply, in that
  order; a query identical to another, too short, or already in the de-dupe set
  is skipped. A claim with no relation/quantifier/anchor token that yields no
  query goes to `unassailable` with a fixed reason.
- **Rows:** `{source_claim, query, strategy, reason}` with `reason` a capped fixed
  phrase ("negated universal quantifier", "added counterexample cue from goal",
  ...). Per-strategy `counts`; rows ranked by strategy priority then claim order,
  capped to `max_rows`.
- **Ready-to-paste next actions:** `search_params` = `web_search` params for the
  top challenge query; `planner_params` = `query_planner.add` params carrying the
  challenge queries as `pending` with a `source_claim` note. Omitted with a hint
  when there are no challenges.
- **generate_interface:** `interface.build_interface` — header
  `[counterevidence_plan] (label)`,
  `Claims: <n>  Challenges: <c>  Rows: <r>  Bias risk: <bool>`, capped
  `<strategy> <query> — <reason>` rows and a capped `Next:` line via
  `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"op":"plan","claims":[{text,confidence,evidence:[...]}]}`.
- **get_action_summary:** `counterevidence_plan: <op> -> claims=<n> rows=<r> bias=<bool>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, no
  network/file/shell I/O, no execution, no secrets; bounded claims/rows/chars;
  never mutates another tab. No new shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `counterevidence_plan`,
   `web_search`, `query_planner`, `claim_verdict`.
2. `{"open_app":"counterevidence_plan","params":{}}` → READ header + "plan" hint.
3. Plan three claims: (a) "all requests are fast" with confidence 90 and five
   support sources but no contradiction, (b) "X increases Y" with one
   `stance=contradicts` source, (c) a bare nominal claim → READ `rows` with
   distinct strategies, `counts`, `challenges`, `unassailable` and
   `bias_flag=true` (driven by claim a).
4. READ `search_params` and `planner_params`; paste `search_params` into
   `web_search` and `planner_params` into `query_planner` → READ accepted params.
5. De-dupe path: put one emitted query in `tried` and re-run → READ it absent from
   `rows` (counted implicitly, not fabricated).
6. Override paths: `strategies=["negate_quantifier","scope_challenge"]` → READ only
   those strategies and updated `counts`; `min_confidence=95` → READ
   `bias_flag=false` for the 90-confidence claim.
7. Caps/edges: 12 claims with `max_claims=8`, `max_rows=10` → READ
   `truncated=true` and exactly 10 rows.
8. Error paths: empty `claims`, malformed JSON, `{"op":"nope"}`,
   `strategies=["bogus"]`, `min_confidence=200` → each READ a clean
   `success=False`; `{"op":"clear"}` → READ empty.
9. `{"list_tabs":true}` → confirm a single counterevidence-plan tab;
   `{"close_tab":"<id>"}` → close it.

## Owning dept: **net**

Rationale: it is mid-research-loop work beside `claim_verdict`, `evidence_matrix`
and `query_planner`, offline and stdlib-only with tab state and no network calls
of its own. Queue rank: **first in the net queue** — net is fully built/idle (its
only pending app is `query_reformer`), and while the loop verifies, compares and
synthesizes evidence, nothing actively tries to disconfirm the leading claim, so
confirmation bias ships as certainty and the disconfirmation angle is re-derived
(or skipped) every turn. It does not overlap `query_reformer` (dead-end query
rewriting), `query_planner` (query ledger/`next`), `source_compare` (two sources'
contradictions), `evidence_matrix` (current conflicts/coverage), `claim_verdict`
(weighs known support/contradiction) or `answer_review` (draft coverage/citations).
Proposed by ideate 2026-11-18.
